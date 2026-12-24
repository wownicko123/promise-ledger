"""Tests for pipeline/series.py (official statistics). Offline: fixtures stand in for every publisher.

Where the fixtures come from (tests/fixtures/series): each file starts from the real response sample recorded
in the research notes (A6) and is extended with a few more rows in the same format. Three things in them were
NOT seen in a real response and are therefore assumptions the first live run has to confirm:
  * the BLS files: built from BLS's documentation, because bls.gov could not be reached when A6 was compiled;
  * the quoting of data rows in the EIA file (only the header row was seen), so both styles appear;
  * ONS `releaseDate` (assumed to be an ISO date) and how ONS labels a window that crosses a year end (left out).

Run the whole catalogue against the fixtures into a folder of your choice:

    python tests/test_series.py /tmp/some-ledger
"""
import json
import re
import sys
import types
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "pipeline") not in sys.path:
    sys.path.insert(0, str(ROOT / "pipeline"))

import series as S  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "series"
SPECS = {e["key"]: e for e in S.load_config()}
WINDOWED = {"mgsx", "mgsc", "mgwy", "lf24", "mgrz", "lf2s", "lf69", "ap2y"}   # three-month averages in the real data
D = Decimal


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


class HttpError(Exception):
    """Shaped like requests.HTTPError: carries a response with a status code."""

    def __init__(self, status: int):
        super().__init__(f"{status} error")
        self.response = types.SimpleNamespace(status_code=status)


class FakeNet:
    """Stands in for the network. `fail` maps part of an address to an HTTP status (int) or to the text
    that comes back instead (str); `edit` maps part of an address to a function that alters the real fixture."""

    def __init__(self, fail=None, edit=None):
        self.fail, self.edit, self.count, self.posts = fail or {}, edit or {}, 0, []

    def _answer(self, url: str, text_for) -> str:
        self.count += 1
        for part, what in self.fail.items():
            if part in url:
                if isinstance(what, int):
                    raise HttpError(what)
                return what
        text = text_for()
        for part, fn in self.edit.items():
            if part in url:
                text = fn(text)
        return text

    def get(self, url: str) -> str:
        return self._answer(url, lambda: self._route(url))

    def post_json(self, url: str, payload: dict) -> str:
        self.posts.append((url, payload))
        return self._answer(url, lambda: self._bls(payload))

    @staticmethod
    def _bls(payload: dict) -> str:
        data = json.loads(fx("bls_2010_2019.json" if payload["startyear"] == "2010" else "bls_2020_2026.json"))
        data["Results"]["series"] = [s for s in data["Results"]["series"] if s["seriesID"] in payload["seriesid"]]
        if payload.get("catalog"):
            for s in data["Results"]["series"]:
                s["catalog"] = {"series_title": TITLES[s["seriesID"]], "series_id": s["seriesID"]}
        return json.dumps(data)

    @staticmethod
    def _route(url: str) -> str:
        if "ons.gov.uk" in url:
            cdid, dataset = re.search(r"/timeseries/([a-z0-9]+)/([a-z0-9]+)", url).groups()
            name = {"j5ii": "ons_j5ii.json", "ihyq": f"ons_ihyq_{dataset}.json"}.get(cdid) or (
                "ons_mgsx.json" if cdid in WINDOWED else "ons_d7g7.json")
            data = json.loads(fx(name))
            data["description"]["cdid"] = cdid.upper()
            return json.dumps(data)
        if "bankofengland" in url:
            return fx("boe_bank_rate.csv" if "IUDBEDR" in url else "boe_mortgage.csv")
        if "worldbank" in url:
            country, indicator = re.search(r"/country/([A-Z]{3})/indicator/([A-Z0-9.]+)", url).groups()
            data = json.loads(fx("worldbank_gbr_military.json"))
            for row in data[1]:
                row["countryiso3code"], row["indicator"]["id"] = country, indicator
            return json.dumps(data)
        for part, name in (("debt_to_penny", "treasury_debt.csv"), ("mts_table_9", "treasury_customs.json"),
                           ("newyorkfed", "nyfed_effr.json"), ("eia.gov", "eia_mer.csv"), ("freddiemac", "pmms.csv"),
                           ("data.cdc.gov", "cdc_overdose.json")):
            if part in url:
                return fx(name)
        raise HttpError(404)


TITLES = {"CUUR0000SA0": "All items in U.S. city average, all urban consumers, not seasonally adjusted",
          "LNS14000000": "(Seas) Unemployment Rate", "CES0000000001": "All employees, thousands, total nonfarm, seasonally adjusted",
          "CES0500000003": "Average hourly earnings of all employees, total private, seasonally adjusted",
          "CUSR0000SA0E": "Energy in U.S. city average, all urban consumers, seasonally adjusted",
          "APU000074714": "Gasoline, unleaded regular, per gallon/3.785 liters in U.S. city average, average price"}


def dry_run(root, **kw) -> dict:
    """The whole catalogue (or `only`) against the fixtures, written to `root`."""
    only = kw.pop("only", None)
    return S.run(Path(root), only=only, net=FakeNet(**kw))


def stored(root, key) -> dict:
    return json.loads((Path(root) / "series" / f"{key}.json").read_text(encoding="utf-8"))


def parse(family: str, fixture: str, key: str, **over):
    notes = []
    return dict(S.PARSERS[family](fx(fixture), {**SPECS[key], **over}, notes)), notes


# ---------------------------------------------------------------- one parsing test per source family

def test_ons_plain_series_reads_the_list_it_is_told_to():
    months, notes = parse("ons", "ons_d7g7.json", "uk-cpi-annual-rate")
    assert months["2026-11"] == D("3.6") and notes == []
    assert "2024-02" not in months                      # a blank value is a missing month, not a zero
    assert "1989-01" not in months
    years, _ = parse("ons", "ons_d7g7.json", "uk-cpi-annual-rate", read="years")
    assert years["2025"] == D("3.4")
    quarters, _ = parse("ons", "ons_d7g7.json", "uk-cpi-annual-rate", read="quarters")
    assert "2026-Q3" in quarters


def test_ons_refuses_a_response_for_another_series_or_another_shape():
    with pytest.raises(S.Problem, match="asked for L55O but the response is for D7G7"):
        parse("ons", "ons_d7g7.json", "uk-cpih-annual-rate")
    with pytest.raises(S.Problem, match="not JSON: <html>"):
        S.parse_ons("<html><body>Access denied</body></html>", SPECS["uk-cpi-annual-rate"], [])


def test_ons_three_month_average_is_filed_under_the_last_month_of_its_window():
    months, notes = parse("ons", "ons_mgsx.json", "uk-unemployment-rate")
    assert months["2026-10"] == D("4.7")                # ONS: date '2026 SEP', label '2026 AUG-OCT'
    assert "2026-09" in months and "2026-02" not in months and notes == ["window"]
    data = json.loads(fx("ons_mgsx.json"))
    data["months"].append({**data["months"][0], "date": "2025 DEC", "label": "2025 NOV-2026 JAN", "value": "4.9"})
    assert dict(S.parse_ons(json.dumps(data), SPECS["uk-unemployment-rate"], []))["2026-01"] == D("4.9")   # across a year end
    data["months"][0]["label"] = data["months"][0]["date"]           # one item without a window
    with pytest.raises(S.Problem, match="filed under the middle month and 1 are not"):
        S.parse_ons(json.dumps(data), SPECS["uk-unemployment-rate"], [])
    data["months"][0]["label"] = "2025 JUN-AUG"                      # a window the date does not belong to
    with pytest.raises(S.Problem, match="neither the middle nor the last month"):
        S.parse_ons(json.dumps(data), SPECS["uk-unemployment-rate"], [])


def test_ons_zero_placeholders_sign_and_faster_dataset(tmp_path):
    data = json.loads(fx("ons_d7g7.json"))
    data["quarters"][0]["value"] = "0"
    spec = {**SPECS["uk-gdp-per-head"], "series_id": "D7G7"}
    assert data["quarters"][0]["date"] == "2023 Q1" and "2023-Q1" not in dict(S.parse_ons(json.dumps(data), spec, []))
    dry_run(tmp_path, only=["uk-public-sector-net-borrowing", "uk-gdp-growth-quarterly"])
    assert stored(tmp_path, "uk-public-sector-net-borrowing")["points"][-1] == ["2026-11", 8675]   # ONS holds -8675
    assert stored(tmp_path, "uk-gdp-growth-quarterly")["points"][-1][0] == "2026-Q3"   # PN2 was released later than QNA


def test_bank_of_england_csv():
    daily, _ = parse("boe", "boe_bank_rate.csv", "uk-bank-rate")
    assert daily["2024-01-02"] == D("5.25") and daily["2026-12-22"] == D("4")
    monthly, _ = parse("boe", "boe_mortgage.csv", "uk-mortgage-rate-2yr-fixed-75ltv")
    assert monthly["2025-01"] == D("4.63") and monthly["2026-11"] == D("5.3")
    blank, _ = parse("boe", "boe_mortgage.csv", "uk-mortgage-rate-svr", series_id="CFMHSDE")
    assert "2026-11" not in blank and blank["2026-10"] == D("4")     # a blank cell is "not yet published"
    with pytest.raises(S.Problem, match="no column IUMBV34 in the Bank of England file: DATE,IUDBEDR"):
        parse("boe", "boe_bank_rate.csv", "uk-mortgage-rate-2yr-fixed-75ltv")


def test_treasury_csv_and_json():
    total, _ = parse("treasury", "treasury_debt.csv", "us-federal-debt-total")
    public, _ = parse("treasury", "treasury_debt.csv", "us-federal-debt-held-by-public")
    assert total["2026-12-22"] == D("40865066749677.99") and public["2026-12-22"] == D("33058462227029.14")
    customs, _ = parse("treasury", "treasury_customs.json", "us-customs-duties-revenue")
    assert customs["2026-11"] == D("19903224272.34") and len(customs) == 14
    data = json.loads(fx("treasury_customs.json"))
    data["meta"]["total-pages"] = 2
    with pytest.raises(S.Problem, match="2 pages"):
        S.parse_treasury(json.dumps(data), SPECS["us-customs-duties-revenue"], [])
    data["meta"]["total-pages"], data["data"][3]["classification_desc"] = 1, "Excise Taxes"
    with pytest.raises(S.Problem, match="also holds"):
        S.parse_treasury(json.dumps(data), SPECS["us-customs-duties-revenue"], [])


def test_new_york_fed_json():
    rate, _ = parse("nyfed", "nyfed_effr.json", "us-fed-funds-effective-rate")
    low, _ = parse("nyfed", "nyfed_effr.json", "us-fed-funds-target-range-lower")
    high, _ = parse("nyfed", "nyfed_effr.json", "us-fed-funds-target-range-upper")
    assert (rate["2026-10-26"], low["2026-10-26"], high["2026-10-26"]) == (D("3.88"), D("3.75"), D("4"))
    with pytest.raises(S.Problem, match="no refRates"):
        S.parse_nyfed('{"error":"bad request"}', SPECS["us-fed-funds-effective-rate"], [])


def test_eia_monthly_energy_review_csv():
    oil, _ = parse("eia", "eia_mer.csv", "us-crude-oil-production")
    assert oil["2026-08"] == D("13850.419") and len(oil) == 20
    assert not any(p.endswith("-13") for p in oil) and "2026-09" not in oil   # annual rows and 'Not Available'
    power, _ = parse("eia", "eia_mer.csv", "us-residential-electricity-price")     # fully quoted rows
    assert power["2026-06"] == D("18.34")
    with pytest.raises(S.Problem, match="no rows for XXXXXXX"):
        parse("eia", "eia_mer.csv", "us-crude-oil-production", series_id="XXXXXXX")


def test_freddie_mac_csv_with_mixed_quoting():
    rates, _ = parse("freddiemac", "pmms.csv", "us-mortgage-rate-30yr-fixed")
    assert rates["1971-04-02"] == D("7.33") and rates["2010-01-07"] == D("5.09") and rates["2026-12-17"] == D("7.15")


def test_cdc_socrata_json():
    deaths, _ = parse("cdc", "cdc_overdose.json", "us-drug-overdose-deaths-12-month")
    assert deaths["2026-03"] == D("68093") and len(deaths) == 15      # predicted_value; Alaska and other indicators ignored
    spec = {**SPECS["us-drug-overdose-deaths-12-month"], "data_url": "https://data.cdc.gov/x.json?$limit=17"}
    with pytest.raises(S.Problem, match="full"):
        S.parse_cdc(fx("cdc_overdose.json"), spec, [])


def test_world_bank_json():
    share, _ = parse("worldbank", "worldbank_gbr_military.json", "uk-defence-spending-pct-gdp-sipri")
    assert share["2025"] == D("2.3532641541") and "2026" not in share   # exact digits kept; null is missing
    with pytest.raises(S.Problem, match="a row is MS.MIL.XPND.GD.ZS GBR"):
        parse("worldbank", "worldbank_gbr_military.json", "us-defense-spending-pct-gdp-sipri")
    with pytest.raises(S.Problem, match="not a World Bank response"):
        S.parse_worldbank('[{"message":[{"id":"120","key":"Invalid value"}]}]', SPECS["us-defense-spending-pct-gdp-sipri"], [])


def test_bls_json():
    texts = [fx("bls_2010_2019.json"), fx("bls_2020_2026.json")]
    notes = []
    cpi = dict(S.parse_bls(texts, SPECS["us-cpi-index"], notes))
    assert cpi["2026-11"] == D("330.516") and cpi["2017-01"] == D("245.556")
    assert "2025-10" not in cpi and not any(p.endswith("-13") for p in cpi)     # '-' is a missing month; M13 is annual
    assert notes == ["title not checked (no BLS key)"]
    refused = json.dumps({"status": "REQUEST_NOT_PROCESSED", "message": ["daily threshold reached"], "Results": {}})
    with pytest.raises(S.Problem, match="BLS did not answer the request: .*daily threshold"):
        S.parse_bls([refused], SPECS["us-cpi-index"], [])


# ---------------------------------------------------------------- derived series

MONTHLY = [("2024-01", D("200")), ("2024-02", D("202")), ("2025-01", D("206")), ("2025-02", D("0")), ("2025-03", D("210"))]


def test_derived_operations_are_exact():
    out = dict(S.derive(MONTHLY, {"op": "pct_change_year"}))
    assert out == {"2025-01": D("3"), "2025-02": D("-100")}          # no value where the year-earlier month is missing
    assert dict(S.derive(MONTHLY, {"op": "change_since", "date": "2024-02"}))["2025-03"] == D("8")
    assert "2024-01" not in dict(S.derive(MONTHLY, {"op": "change_since", "date": "2024-02"}))
    assert dict(S.derive(MONTHLY, {"op": "pct_change_since", "date": "2024-01"}))["2025-03"] == D("5")
    assert dict(S.derive(MONTHLY, {"op": "index_to", "date": "2025-01"}))["2024-01"].quantize(D("0.001")) == D("97.087")
    assert dict(S.derive(MONTHLY, {"op": "scale", "factor": "0.000001"}))["2024-01"] == D("0.0002")
    assert dict(S.derive([("2025", D("0.1")), ("2026", D("0.3"))], {"op": "change_since", "date": "2025"}))["2026"] == D("0.2")
    rounded = dict(S.derive([("2025-01", D("300")), ("2026-01", D("308.85"))], {"op": "pct_change_year", "round": 1}))
    assert rounded == {"2026-01": D("3.0")}                           # 2.95 rounds half away from zero
    with pytest.raises(S.Problem, match="no figure for 2019-01"):
        S.derive(MONTHLY, {"op": "change_since", "date": "2019-01"})
    with pytest.raises(S.Problem, match="zero"):
        S.derive(MONTHLY, {"op": "pct_change_since", "date": "2025-02"})


def test_financial_year_totals_need_all_twelve_months():
    points = [(f"{y}-{m:02d}", D(m)) for y in (2023, 2024, 2025) for m in range(1, 13) if (y, m) != (2025, 2)]
    assert S.derive(points, {"op": "sum_financial_year"}) == [("2024-03", D(78))]   # 2024-25 lacks February 2025
    with pytest.raises(S.Problem, match="monthly"):
        S.derive([("2024-Q1", D(1))], {"op": "sum_financial_year"})


def test_derived_series_in_the_catalogue(tmp_path):
    dry_run(tmp_path, only=["us-cpi-inflation", "us-nonfarm-payroll-jobs-since-jan-2017", "us-cpi-energy-change-since-jan-2025",
                            "us-federal-debt-total-millions", "uk-public-sector-net-borrowing-financial-year"])
    jobs, level = stored(tmp_path, "us-nonfarm-payroll-jobs-since-jan-2017"), dict(stored(tmp_path, "us-nonfarm-payroll-jobs")["points"])
    assert jobs["points"][0] == ["2017-01", 0] and jobs["points"][-1] == ["2026-11", level["2026-11"] - level["2017-01"]]
    assert jobs["units"] == "thousands of jobs added since January 2017" and jobs["confirmed"] is True
    rate = dict(stored(tmp_path, "us-cpi-inflation")["points"])
    assert rate["2026-11"] == 2.7 and "2025-10" not in rate and "2026-10" not in rate    # the October 2025 gap
    energy = stored(tmp_path, "us-cpi-energy-change-since-jan-2025")["points"]
    assert energy[0] == ["2025-01", 0] and all(isinstance(v, (int, float)) for _p, v in energy)
    assert stored(tmp_path, "us-federal-debt-total-millions")["points"][-1] == ["2026-12-22", 40865067]
    fy = stored(tmp_path, "uk-public-sector-net-borrowing-financial-year")
    monthly = dict(stored(tmp_path, "uk-public-sector-net-borrowing")["points"])
    year = [f"2025-{m:02d}" for m in range(4, 13)] + [f"2026-{m:02d}" for m in range(1, 4)]
    assert fy["points"][-1] == ["2026-03", sum(monthly[m] for m in year)] and fy["frequency"] == "annual"


# ---------------------------------------------------------------- guards

GOOD = [(f"2025-{m:02d}", D(m)) for m in range(1, 13)]
MONTHLY_SPEC = {"frequency": "monthly"}


def old_file(n: int, newest: str = "2025-12") -> dict:
    return {"points": [[f"x{i}", 1] for i in range(n - 1)] + [[newest, 1]]}


def test_each_guard():
    S.guard(MONTHLY_SPEC, GOOD, None)
    S.guard(MONTHLY_SPEC, GOOD, old_file(15))                                     # exactly 80% of the stored file
    cases = [
        (GOOD[:11], None, "only 11 points; a monthly series needs at least 12"),
        ([("2022", D(1)), ("2023", D(1)), ("2024", D(1))], None, "only 3 points; a annual series needs at least 4"),
        (GOOD[:5] + [GOOD[4]] + GOOD[5:], None, "period 2025-05 appears more than once"),
        (GOOD[1:] + GOOD[:1], None, "not strictly increasing"),
        (GOOD[:11] + [("2025-12", D("NaN"))], None, "not a finite number"),
        (GOOD[:11] + [("2025-Q4", D(1))], None, "not all of one kind"),
        (GOOD[:11] + [("December 2025", D(1))], None, "not all of one kind"),
        (GOOD, old_file(12, "2026-01"), "newest period 2025-12 is older than the stored file's 2026-01"),
        (GOOD, old_file(16), "12 points is fewer than 80% of the stored file's 16"),
        (GOOD, old_file(12, "2025-12-31"), "periods changed kind"),
    ]
    for points, old, message in cases:
        spec = {"frequency": "annual"} if "annual" in message else MONTHLY_SPEC
        with pytest.raises(S.Problem, match=re.escape(message)):
            S.guard(spec, points, old)


def test_a_failed_guard_keeps_the_stored_file(tmp_path):
    dry_run(tmp_path, only=["uk-mortgage-rate-svr"])
    path = tmp_path / "series" / "uk-mortgage-rate-svr.json"
    before = path.read_bytes()

    def shorter(text):                                   # the newest 13 months only: enough points, but under 80%
        return "\n".join(text.splitlines()[:1] + text.splitlines()[-13:])

    report = dry_run(tmp_path, only=["uk-bank-rate", "uk-mortgage-rate-svr"], edit={"IUMTLMV": shorter})
    assert report["stored"] == 1 and "13 points is fewer than 80% of the stored file's 23" in report["failed_why"]["uk-mortgage-rate-svr"]
    assert path.read_bytes() == before


# ---------------------------------------------------------------- isolation and the run report

def test_one_source_failing_leaves_the_others_written_and_its_old_file_untouched(tmp_path):
    old = tmp_path / "series" / "uk-bank-rate.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"key":"uk-bank-rate","points":[["2026-12-01",4]]}')
    report = dry_run(tmp_path, fail={"bankofengland": 503, "worldbank": "<html><title>Service unavailable</title></html>",
                                     "debt_to_penny": "record_date,amount\n2026-12-22,1\n"})
    assert report["failed_why"]["uk-bank-rate"] == "HTTP 503"
    assert report["failed_why"]["uk-defence-spending-pct-gdp-sipri"].startswith("not JSON: <html><title>Service unavailable")
    assert "no column tot_pub_debt_out_amt in the Treasury file: record_date,amount 2026-12-22,1" in report["failed_why"]["us-federal-debt-total"]
    assert "us-federal-debt-total was not stored in this run" in report["failed_why"]["us-federal-debt-total-millions"]
    assert report["failed"] == 4 + 3 + 3 and report["stored"] == len(SPECS) - 10
    assert report["error"].startswith("10 of 69 series kept their last good copy: us-federal-debt-total, ")
    assert "ok" not in report                            # `ok` belongs to common.Report: the site reads it as a yes/no
    assert old.read_text() == '{"key":"uk-bank-rate","points":[["2026-12-01",4]]}'
    assert not (tmp_path / "series" / "uk-defence-spending-pct-gdp-sipri.json").exists()
    assert stored(tmp_path, "uk-cpi-annual-rate")["points"] and stored(tmp_path, "us-customs-duties-revenue")["points"]


def test_report_stays_small_even_when_most_series_fail(tmp_path):
    report = dry_run(tmp_path, fail={"ons.gov.uk": "<html>" + "x" * 500, "bls.gov": 429, "eia.gov": 403})
    assert report["failed"] > 45 and len(json.dumps(report)) <= S.REPORT_LIMIT
    assert all(len(v) <= 170 for v in report["failed_why"].values())
    assert report["failed_more"] == report["failed"] - len(report["failed_why"])
    with pytest.raises(RuntimeError, match="no series could be stored"):
        dry_run(tmp_path / "empty", only=["uk-cpi-annual-rate", "uk-bank-rate"], fail={"": 500})
    assert not (tmp_path / "empty").exists()


def test_whole_catalogue_against_the_fixtures(tmp_path):
    report = dry_run(tmp_path)
    assert report["failed"] == 0 and report["stored"] == report["series"] == len(SPECS), report["failed_why"]
    assert "error" not in report
    assert len(json.dumps(report)) <= S.REPORT_LIMIT
    assert set(report["unconfirmed"]) == {k for k, e in SPECS.items() if not e["confirmed"]}
    for key, spec in SPECS.items():
        rec = stored(tmp_path, key)
        assert list(rec)[:9] == ["key", "country", "geography", "name", "topic", "publisher", "page_url", "units", "frequency"]
        assert rec["units"] == spec["units"] and rec["aliases"] == spec["aliases"] and rec["confirmed"] is spec["confirmed"]
        assert rec["caveats"].endswith(spec["caveats"]) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", rec["updated"])
        periods = [p for p, _v in rec["points"]]
        assert periods == sorted(set(periods)) and periods[0][:4] >= "2010", key
        assert len({S.kind_of(p) for p in periods}) == 1 and S.kind_of(periods[0]), key
        assert all(type(v) in (int, float) for _p, v in rec["points"]), key
    window = stored(tmp_path, "uk-unemployment-rate")
    assert window["caveats"].startswith(S.WINDOW_NOTE) and window["points"][-1] == ["2026-10", 4.7]
    assert stored(tmp_path, "uk-cpi-annual-rate")["tolerance"] == 0.05 and "tolerance" not in stored(tmp_path, "uk-cpi-index")


def test_window_only_source_adds_to_what_is_stored_and_loose_rounding_drops_the_tolerance(tmp_path):
    old = tmp_path / "series" / "us-fed-funds-effective-rate.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"key":"us-fed-funds-effective-rate","points":[["2025-01-02",4.33],["2026-10-26",9.99]]}')
    extra = lambda text: text.replace("22 Dec 2026,4", "22 Dec 2026,4.125")      # noqa: E731
    report = dry_run(tmp_path, only=["us-fed-funds-effective-rate", "uk-bank-rate"], edit={"IUDBEDR": extra})
    points = stored(tmp_path, "us-fed-funds-effective-rate")["points"]
    assert points[0] == ["2025-01-02", 4.33] and points[-1] == ["2026-10-26", 3.88] and len(points) == 16
    assert "tolerance" not in stored(tmp_path, "uk-bank-rate")
    assert report["notes"] == ["uk-bank-rate: tolerance left out: values have more than 2 decimal place(s)"]


# ---------------------------------------------------------------- unconfirmed series are checked on arrival

def unconfirmed(tmp_path, *keys):
    """The real catalogue with these series marked unconfirmed, as a new entry is before its first live run."""
    base = {SPECS[k]["derived"]["from"] for k in keys if SPECS[k]["family"] == "derived"} | set(keys)
    entries = [{**e, "confirmed": False} if e["key"] in base or (e["family"] == "derived" and e["derived"]["from"] in base) else e for e in S.load_config()]
    f = tmp_path / "series.yml"
    f.write_text(json.dumps(entries), encoding="utf-8")                  # JSON is YAML
    return f


def rename(old: str, new: str):
    return lambda text: text.replace(old, new)


def test_unconfirmed_series_is_stored_only_if_the_response_names_it(tmp_path):
    both = ["us-unemployment-rate", "us-gasoline-price-bls"]
    report = S.run(tmp_path, only=both, config=unconfirmed(tmp_path, *both), net=FakeNet(edit={"bls.gov": rename("LNS14000000", "LNS14000001")}))
    assert "does not name LNS14000000" in report["failed_why"]["us-unemployment-rate"]
    assert not (tmp_path / "series" / "us-unemployment-rate.json").exists()
    assert report["unconfirmed"]["us-gasoline-price-bls"].startswith("stored, id and range checks passed; 130 points, latest 2026-11 = ")
    assert stored(tmp_path, "us-gasoline-price-bls")["confirmed"] is False


def test_unconfirmed_series_is_stored_only_if_every_value_is_plausible(tmp_path):
    def wrong(text):                                     # one month of the unemployment rate comes back as 61.3
        data = json.loads(text)
        next(s for s in data["Results"]["series"] if s["seriesID"] == "LNS14000000")["data"][3]["value"] = "61.3"
        return json.dumps(data)

    report = dry_run(tmp_path, only=["us-unemployment-rate", "us-cpi-inflation"], edit={"bls.gov": wrong})
    assert "outside the sanity range 1 to 30" in report["failed_why"]["us-unemployment-rate"]
    assert "nothing stored" in report["failed_why"]["us-unemployment-rate"]
    assert sorted(p.name for p in (tmp_path / "series").iterdir()) == ["us-cpi-index.json", "us-cpi-inflation.json"]
    with pytest.raises(S.Problem, match="no sanity range"):
        S.arrival_checks({"confirmed": False}, GOOD)


def test_bls_key_allows_one_request_checks_titles_and_never_leaks(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BLS_API_KEY", "s3cr3t-key-value")
    net = FakeNet()
    both = ["us-unemployment-rate", "us-nonfarm-payroll-jobs"]
    report = S.run(tmp_path, only=both, config=unconfirmed(tmp_path, *both), net=net)
    assert [(u, p["startyear"], p["catalog"], p["registrationkey"]) for u, p in net.posts] == [(S.BLS_V2, "2010", True, "s3cr3t-key-value")]
    assert "title '(Seas) Unemployment Rate'" in report["unconfirmed"]["us-unemployment-rate"]
    everything = json.dumps(report) + "".join(p.read_text() for p in (tmp_path / "series").iterdir()) + capsys.readouterr().out
    assert "s3cr3t" not in everything
    swapped = rename("(Seas) Unemployment Rate", "(Seas) Employment Level")
    report = S.run(tmp_path / "b", only=["us-unemployment-rate", "us-nonfarm-payroll-jobs"], net=FakeNet(edit={"bls.gov": swapped}))
    assert "does not mention ['unemployment rate']" in report["failed_why"]["us-unemployment-rate"]
    assert not (tmp_path / "b" / "series" / "us-unemployment-rate.json").exists()


def test_without_a_key_bls_is_asked_in_ten_year_spans(tmp_path, monkeypatch):
    monkeypatch.delenv("BLS_API_KEY", raising=False)
    net = FakeNet()
    S.run(tmp_path, only=["us-unemployment-rate"], net=net)
    assert [(u, p["startyear"], p["endyear"]) for u, p in net.posts][0] == (S.BLS_V1, "2010", "2019")
    assert len(net.posts) == 2 and net.posts[1][1]["startyear"] == "2020"       # two requests cover 2010 to now
    assert all("registrationkey" not in p and p["seriesid"] == ["LNS14000000"] for _u, p in net.posts)


# ---------------------------------------------------------------- the two config files

def test_series_yml_is_complete_and_never_uses_fred():
    entries = S.load_config()
    assert S.check_config(entries) == []
    keys = [e["key"] for e in entries]
    assert len(keys) == len(set(keys))
    for e in entries:
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", e["key"]), e["key"]
        assert e["units"] and e["aliases"] and e["page_url"].startswith("https://"), e["key"]
        assert not re.search(r"\bfred\b|stlouisfed", json.dumps(e), re.I), e["key"]
        if not e["confirmed"]:
            assert e["sanity"]["min"] < e["sanity"]["max"] and e["caveats"].startswith("UNCONFIRMED"), e["key"]
        if e["family"] == "derived":
            assert SPECS[e["derived"]["from"]]["confirmed"] or not e["confirmed"], e["key"]
    # confirmed on 24 December 2026: the live figures matched, month by month, those BLS prints at https://www.bls.gov/eag/eag.us.htm
    assert sum(1 for e in entries if e["family"] == "bls") == 6 and all(e["confirmed"] for e in entries if e["family"] == "bls")
    assert all(e["page_url"].startswith("https://data.bls.gov/timeseries/") for e in entries if "Bureau of Labor" in e["publisher"])


def test_check_config_catches_the_mistakes_that_matter():
    good = SPECS["us-unemployment-rate"]
    bad = [{**good, "key": "US_Unemployment"}, {**good, "confirmed": False, "sanity": None}, {**good, "key": "a", "units": ""},
           {**good, "key": "b", "caveats": "see fred.stlouisfed.org"}, {**good, "key": "b"},
           {**SPECS["us-cpi-inflation"], "key": "c", "confirmed": True}, good, {**SPECS["us-cpi-index"], "confirmed": False}]
    errs = " | ".join(S.check_config(bad))
    for message in ("key is not kebab-case", "needs sanity", "a: no units", "b: mentions FRED", "b: key used twice",
                    "c: cannot be confirmed while us-cpi-index is not"):
        assert message in errs, message


def test_every_series_key_in_promises_yml_exists_and_units_are_set():
    promises = yaml.safe_load((ROOT / "pipeline" / "config" / "promises.yml").read_text(encoding="utf-8"))
    mapped = {p["key"]: p["pair"] for p in promises if (p.get("pair") or {}).get("series_key")}
    assert mapped, "no pair is mapped to a series"
    for key, pair in mapped.items():
        assert pair["series_key"] in SPECS, f"{key}: {pair['series_key']} is not in series.yml"
        assert pair.get("target_unit"), f"{key}: mapped but no target_unit"


if __name__ == "__main__":
    print(json.dumps(dry_run(sys.argv[1]), indent=1))

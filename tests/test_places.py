"""Tests for pipeline/places.py.

The first part checks the joins on small made-up files. The second part looks at the real
ledger/places and docs/topojson files and is skipped when they have not been built yet.
"""
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

import places as PL  # noqa: E402
from common import read_json, read_jsonl  # noqa: E402


# ---------------------------------------------------------------- small helpers

def test_the_states_table_is_complete_and_consistent():
    codes = [c for c, _, _ in PL.US_STATES]
    assert len(PL.US_STATES) == 56 and len(set(codes)) == 56 and len(PL.STATE_OF_FIPS) == 56
    assert {"DC", "PR", "GU", "VI", "AS", "MP"} <= set(codes) and len(set(codes) - {"DC", "PR", "GU", "VI", "AS", "MP"}) == 50
    assert all(re.fullmatch(r"[A-Z]{2}", c) and re.fullmatch(r"\d{2}", f) and n for c, f, n in PL.US_STATES)
    assert (PL.STATE_NAME["TX"], PL.STATE_OF_FIPS["48"], PL.STATE_OF_FIPS["11"]) == ("Texas", "TX", "DC")


def test_county_names_are_compared_without_the_kind_of_place():
    same = [("Travis County", "Travis"), ("Orleans Parish", "Orleans"), ("Alexandria city", "Alexandria"), ("Doña Ana County", "Dona Ana"),
            ("LaSalle Parish", "La Salle"), ("Juneau City and Borough", "Juneau"), ("St. Louis County", "St. Louis"),
            ("Carson City", "Carson City"), ("Yukon-Koyukuk Census Area", "Yukon-Koyukuk")]
    for a, b in same:
        assert PL.county_key(a) == PL.county_key(b), (a, b)
    for a, b in [("Alaska", "Anchorage"), ("State House District 13", "Aleutians East"), ("Ward 1", "District of Columbia"),
                 ("Oglala County", "Shannon")]:
        assert PL.county_key(a) != PL.county_key(b), (a, b)


def test_fips_codes_and_vote_counts_are_read_strictly():
    assert [PL.fips5(v) for v in ("1001", "01001", "1001.0", 2013, " 48453 ")] == ["01001", "01001", "01001", "02013", "48453"]
    assert [PL.fips5(v) for v in ("", None, "abc", "123456", "1001.5")] == ["", "", "", "", ""]
    assert [PL.whole(v) for v in ("7503", "93003.0", "37,410", 0)] == [7503, 93003, 37410, 0]
    assert [PL.whole(v) for v in ("", None, "n/a", "12.5", "-3")] == [None, None, None, None, None]


def test_district_labels():
    assert PL.district_label("cds", "4821") == "TX-21"
    assert PL.district_label("cds", "0200") == "AK-AL"            # one seat for the whole state
    assert PL.district_label("cds", "1198") == "DC-AL"            # a delegate
    assert PL.district_label("cds", "48ZZ") == "" and PL.district_label("cds", "9901") == ""
    assert PL.district_label("sldu", "48014") == "14" and PL.district_label("sldl", "48046") == "46"
    assert PL.district_label("sldu", "5000A") == "00A" and PL.district_label("sldl", "48ZZZ") == ""
    assert sorted(["TX-21", "TX-10", "TX-9"], key=PL._district_order) == ["TX-9", "TX-10", "TX-21"]


# ---------------------------------------------------------------- county results: join only what is certain

MAP_COUNTIES = {"01001": "Autauga", "02013": "Aleutians East", "02020": "Anchorage", "09001": "Fairfield", "11001": "District of Columbia",
                "46102": "Oglala Lakota", "51059": "Fairfax", "51600": "Fairfax", "72001": "Adjuntas"}
MAP_STATES = {f: n for _, f, n in PL.US_STATES}


def results_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "US_County_Level_Election_Results_08-24"
    repo.mkdir(parents=True)
    (repo / PL.PRES_FILES["2016"][0]).write_text(
        ",votes_dem,votes_gop,total_votes,per_dem,per_gop,diff,per_point_diff,state_abbr,county_name,combined_fips\n"
        "0,93003.0,130413.0,246588.0,0.37,0.52,\"37,410\",15.17%,AK,Alaska,2013\n"          # the statewide total, repeated
        "1,93003.0,130413.0,246588.0,0.37,0.52,\"37,410\",15.17%,AK,Alaska,2020\n"
        "2,5908.0,18110.0,24661.0,0.24,0.73,\"12,202\",49.48%,AL,Autauga County,1001\n"
        "3,2504.0,241.0,2896.0,0.86,0.08,\"2,263\",78.14%,SD,Oglala County,46113\n"          # the county's old code
        "4,260223.0,11553.0,280272.0,0.93,0.04,\"248,670\",88.72%,DC,District of Columbia,11001\n", encoding="utf-8")
    header = "state_name,county_fips,county_name,votes_gop,votes_dem,total_votes,diff,per_gop,per_dem,per_point_diff\n"
    (repo / PL.PRES_FILES["2020"][0]).write_text(
        header + "Alabama,01001,Autauga County,19838,7503,27770,12335,0.71,0.27,0.44\n"
        "Alaska,02901,District 1,3511,3477,7360,34,0.47,0.47,0.0\n"
        "Connecticut,09001,Fairfield County,169039,297505,472990,-128466,0.35,0.62,-0.27\n"
        "Virginia,51059,Fairfax County,168401,419943,600823,-251542,0.28,0.69,-0.41\n"
        "Virginia,51600,Fairfax city,4007,9174,13483,-5167,0.29,0.68,-0.38\n"
        "South Dakota,46102,Oglala Lakota County,297,2829,3200,-2532,0.09,0.88,-0.79\n"
        "Puerto Rico,72001,Adjuntas,1,2,,0,0,0,0\n", encoding="utf-8")                    # no total: cannot be used
    (repo / PL.PRES_FILES["2024"][0]).write_text(
        header + "Alabama,01001,Autauga County,20484,7439,28190,13045.0,0.72,0.26,0.46\n"
        "Alaska,02013,State House District 13,4000,3000,7100,1000,0.5,0.4,0.1\n"             # a made-up code that is a real borough's
        "Connecticut,09110,Capitol Planning Region,1,2,3,-1,0.3,0.6,-0.3\n"
        "District of Columbia,11001,Ward 1,1000,30000,32000,-29000,0.03,0.93,-0.9\n"
        "Virginia,51059,Fairfax County,500,400,800,100,0.6,0.5,0.1\n", encoding="utf-8")       # more votes than the total
    return repo


def test_results_are_attached_only_when_code_and_name_both_agree(tmp_path):
    repo = results_repo(tmp_path)
    kept, left = PL.read_results(repo, "2016", MAP_COUNTIES)
    assert kept == {"01001": {"name": "Autauga County", "D": 5908, "R": 18110, "total": 24661},
                    "11001": {"name": "District of Columbia", "D": 260223, "R": 11553, "total": 280272}}
    assert sorted((r["fips"], r["state"]) for r in left) == [("02013", "AK"), ("02020", "AK"), ("46113", "SD")]
    kept, left = PL.read_results(repo, "2024", MAP_COUNTIES)
    assert set(kept) == {"01001"}
    why = {r["fips"]: r["why"] for r in left}
    assert "Aleutians East" in why["02013"] and "District of Columbia" in why["11001"]
    assert why["09110"] == "FIPS code is not a county in the base map" and "do not add up" in why["51059"]


def test_counties_without_results_have_no_pres_block(tmp_path):
    rows, info = PL.us_counties(MAP_COUNTIES, results_repo(tmp_path))
    by = {r["fips"]: r for r in rows}
    assert [r["fips"] for r in rows] == sorted(MAP_COUNTIES)
    assert by["01001"] == {"fips": "01001", "name": "Autauga County", "state": "AL", "pres": {
        "2016": {"D": 5908, "R": 18110, "total": 24661}, "2020": {"D": 7503, "R": 19838, "total": 27770}, "2024": {"D": 7439, "R": 20484, "total": 28190}}}
    assert by["02013"] == {"fips": "02013", "name": "Aleutians East", "state": "AK"}             # never the statewide or a district total
    assert by["02020"] == {"fips": "02020", "name": "Anchorage", "state": "AK"}
    assert by["72001"] == {"fips": "72001", "name": "Adjuntas", "state": "PR"}
    assert set(by["09001"]["pres"]) == {"2020"} and set(by["11001"]["pres"]) == {"2016"}         # only the years that could be tied
    assert set(by["46102"]["pres"]) == {"2020"}                                                    # the 2016 row has another code: not forced
    assert (by["51059"]["name"], by["51600"]["name"]) == ("Fairfax County", "Fairfax city")       # the full name tells them apart
    assert set(by["51059"]["pres"]) == {"2020"}
    assert info["with_results"] == {"2016": 2, "2020": 5, "2024": 1} and info["without_any_results"] == {"AK": 2, "PR": 1}
    lines = PL.summarise_left_out(info["left_out"])
    assert any(line.startswith("2016 AK: 2 row(s) not attached") for line in lines)
    assert any(line.startswith("2020 PR: 1 row(s) not attached (vote counts") for line in lines)


def test_counties_still_come_out_when_the_results_are_missing(tmp_path):
    rows, info = PL.us_counties(MAP_COUNTIES, None)
    assert len(rows) == len(MAP_COUNTIES) and not any("pres" in r for r in rows)
    assert len(info["notes"]) == 3
    rows, _ = PL.us_counties(MAP_COUNTIES, None, {"01001": {"cds": ["AL-2", "AL-7"], "sldu": ["25"]}}, {"cds", "sldu"})
    assert rows[0] == {"fips": "01001", "name": "Autauga", "state": "AL", "cds": ["AL-2", "AL-7"], "sldu": ["25"]}


def test_district_lists_survive_a_run_that_could_not_read_them():
    earlier = [{"fips": "01001", "name": "Autauga", "state": "AL", "cds": ["AL-2"], "sldu": ["25"], "sldl": ["69", "88"]}]
    rows, _ = PL.us_counties(MAP_COUNTIES, None, previous=earlier)                          # no --census this time
    assert (rows[0]["cds"], rows[0]["sldu"], rows[0]["sldl"]) == (["AL-2"], ["25"], ["69", "88"])
    assert list(rows[0]) == ["fips", "name", "state", "cds", "sldu", "sldl"]
    # the congressional file was read again and now says something else; the other two downloads failed
    rows, _ = PL.us_counties(MAP_COUNTIES, None, {"01001": {"cds": ["AL-2", "AL-7"]}}, {"cds"}, previous=earlier)
    assert (rows[0]["cds"], rows[0]["sldu"], rows[0]["sldl"]) == (["AL-2", "AL-7"], ["25"], ["69", "88"])
    rows, _ = PL.us_counties(MAP_COUNTIES, None, {}, {"cds", "sldu", "sldl"}, previous=earlier)   # read, and the county is in none
    assert rows[0] == {"fips": "01001", "name": "Autauga", "state": "AL"}


def test_states_list_and_notes():
    states, notes = PL.us_states({**MAP_STATES, "69": "Commonwealth of the Northern Mariana Islands", "78": "United States Virgin Islands"})
    assert notes == [] and len(states) == 56 and states[0] == {"code": "AL", "fips": "01", "name": "Alabama"}
    _, notes = PL.us_states({k: v for k, v in MAP_STATES.items() if k != "72"} | {"48": "Tejas", "99": "Atlantis"})
    assert len(notes) == 3 and any("PR" in n for n in notes) and any("Tejas" in n for n in notes) and any("Atlantis" in n for n in notes)


# ---------------------------------------------------------------- Census files (the live download cannot be tested here)

class FakeHttp:
    def __init__(self, files):
        self.files = files

    def text(self, url):
        name = url.rsplit("/", 1)[-1]
        if name not in self.files:
            raise OSError(f"cannot reach {name}")
        return self.files[name]


CD_FILE = ("OID_CD119_20|GEOID_CD119_20|NAMELSAD_CD119_20|AREALAND_CD119_20|OID_COUNTY_20|GEOID_COUNTY_20|NAMELSAD_COUNTY_20|AREALAND_PART|AREAWATER_PART\n"
           "1|4810|Congressional District 10|9|2|48453|Travis County|100|0\n"
           "1|4821|Congressional District 21|9|2|48453|Travis County|200|0\n"
           "1|4835|Congressional District 35|9|2|48453|Travis County|0|50\n"          # meets the county only over water
           "1|0200|Congressional District (at Large)|9|2|02020|Anchorage Municipality|300|0\n"
           "1|48ZZ|not defined|9|2|48453|Travis County|5|0\n"
           "1|0601|Congressional District 1|9|2|48453|Travis County|5|0\n"             # a district in another state: ignored
           "broken line\n")
SLDU_FILE = ("GEOID_COUNTY_20|GEOID_SLDU2024_20|AREALAND_PART\n48453|48014|10\n48453|48021|10\n")   # columns in another order


def test_census_files_are_read_by_column_name():
    got, read_ok, notes = PL.census_overlaps(FakeHttp({PL.CENSUS_FILES["cds"]: CD_FILE, PL.CENSUS_FILES["sldu"]: SLDU_FILE}))
    assert got == {"48453": {"cds": ["TX-10", "TX-21"], "sldu": ["14", "21"]}, "02020": {"cds": ["AK-AL"]}}
    assert read_ok == {"cds", "sldu"}
    assert len(notes) == 1 and PL.CENSUS_FILES["sldl"] in notes[0]                               # the missing file is noted, not fatal


def test_a_failed_or_odd_census_download_leaves_the_fields_out():
    got, read_ok, notes = PL.census_overlaps(FakeHttp({}))
    assert got == {} and read_ok == set() and len(notes) == 3
    got, read_ok, notes = PL.census_overlaps(FakeHttp({PL.CENSUS_FILES["cds"]: "A|B|C\n1|2|3\n", PL.CENSUS_FILES["sldu"]: "",
                                                       PL.CENSUS_FILES["sldl"]: SLDU_FILE}))     # wrong columns, empty, wrong chamber
    assert got == {} and read_ok == set() and len(notes) == 3
    blank = "GEOID_CD119_20|GEOID_COUNTY_20|AREALAND_PART\n|60010|5\n1198|11001|158\n"         # a county in no district is skipped
    got, read_ok, _ = PL.census_overlaps(FakeHttp({PL.CENSUS_FILES["cds"]: blank}))
    assert got == {"11001": {"cds": ["DC-AL"]}} and read_ok == {"cds"}


# ---------------------------------------------------------------- UK

SEATS_CSV = ("full_code,short_code,name,name_cy,gss_code,three_code,nation,region\n"
             "x,UKPARL.2025.YNM,Ynys Môn,,W07000112,YNM,Wales,Wales\n"
             "x,UKPARL.2025.ALD,Aldershot,,E14001063,ALD,England,South East\n"
             "x,UKPARL.2025.ABN,Aberdeen North,,S14000060,ABN,Scotland,Scotland\n")


def test_constituencies_are_read_sorted_and_checked(tmp_path):
    f = tmp_path / "seats.csv"
    f.write_text(SEATS_CSV, encoding="utf-8")
    rows = PL.uk_constituencies(f)
    assert rows == [{"gss": "E14001063", "name": "Aldershot", "nation": "England", "region": "South East"},
                    {"gss": "S14000060", "name": "Aberdeen North", "nation": "Scotland", "region": "Scotland"},
                    {"gss": "W07000112", "name": "Ynys Môn", "nation": "Wales", "region": "Wales"}]
    for bad in (SEATS_CSV + "x,y,Nowhere,,X99,NOW,England,London\n", SEATS_CSV + "x,y,Nowhere,,E14009999,NOW,Cornwall,London\n",
                SEATS_CSV + "x,y,Again,,E14001063,AGN,England,London\n"):
        f.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError):
            PL.uk_constituencies(f)


def test_the_hex_layout_must_match_the_constituency_list(tmp_path):
    codes = {"E14001063", "S14000060"}
    good = {"layout": "odd-r", "hexes": {"E14001063": {"n": "Aldershot", "q": 1, "r": 2}, "S14000060": {"n": "Aberdeen North", "q": 3, "r": 4}}}
    (tmp_path / "hexmaps" / "maps").mkdir(parents=True)
    (tmp_path / "oi-constituencies").mkdir()
    first = tmp_path / "hexmaps" / "maps" / "uk-constituencies-2023.hexjson"
    second = tmp_path / "oi-constituencies" / "uk-constituencies-2024.hexjson"
    first.write_text(json.dumps({"hexes": {"E14001063": {"q": 1, "r": 2}}}), encoding="utf-8")          # a seat short
    second.write_text(json.dumps(good), encoding="utf-8")
    assert PL.find_hex_layout(tmp_path, codes) == second
    first.write_text(json.dumps(good), encoding="utf-8")
    assert PL.find_hex_layout(tmp_path, codes) == first
    stacked = {"hexes": {"E14001063": {"q": 1, "r": 2}, "S14000060": {"q": 1, "r": 2}}}                 # two seats on one hexagon
    first.write_text(json.dumps(stacked), encoding="utf-8")
    second.write_text("not json", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        PL.find_hex_layout(tmp_path, codes)


# ---------------------------------------------------------------- files that are committed

def test_copies_are_left_alone_when_nothing_changed(tmp_path):
    src, dst = tmp_path / "src.json", tmp_path / "out" / "copy.json"
    src.write_bytes(b'{"a": 1}')
    assert PL.copy_if_changed(src, dst) is True and dst.read_bytes() == b'{"a": 1}'
    os.utime(dst, (1_000_000_000, 1_000_000_000))
    assert PL.copy_if_changed(src, dst) is False and dst.stat().st_mtime == 1_000_000_000         # not rewritten
    src.write_bytes(b'{"a": 2}')
    assert PL.copy_if_changed(src, dst) is True and dst.read_bytes() == b'{"a": 2}'
    assert PL.write_text_if_changed(tmp_path / "out" / "README.md", "x") is True
    assert PL.write_text_if_changed(tmp_path / "out" / "README.md", "x") is False


def make_sources(root: Path) -> Path:
    atlas = root / "us-atlas" / "pkg" / "package"
    atlas.mkdir(parents=True)
    topo = {"type": "Topology", "arcs": [], "objects": {
        "counties": {"type": "GeometryCollection", "geometries": [{"id": k, "properties": {"name": v}} for k, v in MAP_COUNTIES.items()]},
        "states": {"type": "GeometryCollection", "geometries": [{"id": k, "properties": {"name": v}} for k, v in MAP_STATES.items()]},
        "nation": {"type": "GeometryCollection", "geometries": []}}}
    (atlas / "counties-10m.json").write_text(json.dumps(topo), encoding="utf-8")
    (atlas / "package.json").write_text(json.dumps({"name": "us-atlas", "version": "3.0.1"}), encoding="utf-8")
    results_repo(root)
    (root / "2025-constituencies").mkdir()
    (root / "2025-constituencies" / "parl_constituencies_2025_nogeom.csv").write_text(SEATS_CSV, encoding="utf-8")
    (root / "hexmaps" / "maps").mkdir(parents=True)
    hexes = {"W07000112": {"n": "Ynys Môn", "q": 0, "r": 0}, "E14001063": {"n": "Aldershot", "q": 1, "r": 0}, "S14000060": {"n": "Aberdeen North", "q": 2, "r": 0}}
    (root / "hexmaps" / "maps" / "uk-constituencies-2023.hexjson").write_text(json.dumps({"layout": "odd-r", "hexes": hexes}), encoding="utf-8")
    return root


def test_build_writes_the_us_files_and_reports_what_it_could_not_do(tmp_path):
    sources, ledger, docs = make_sources(tmp_path / "sources"), tmp_path / "ledger", tmp_path / "docs"
    summary = PL.build(sources, ledger, docs)
    # the made-up constituency list has three seats, not 650, so the UK half must refuse and say so
    assert len(summary["errors"]) == 1 and "650" in summary["errors"][0]
    assert not (ledger / "places" / "uk_constituencies.jsonl").exists() and not (docs / "topojson" / "uk-constituencies.hexjson").exists()
    assert len(read_json(ledger / "places" / "us_states.json")) == 56
    counties = read_jsonl(ledger / "places" / "us_counties.jsonl")
    assert [c["fips"] for c in counties] == sorted(MAP_COUNTIES) and "pres" not in counties[1]
    assert summary["us"]["counties"] == len(MAP_COUNTIES) and summary["us"]["map_rewritten"] is True
    assert any("2024 CT" in line for line in summary["us"]["not_attached"])
    copied = docs / "topojson" / "us-counties-10m.json"
    assert copied.read_bytes() == (sources / "us-atlas" / "pkg" / "package" / "counties-10m.json").read_bytes()
    readme = (docs / "topojson" / "README.md").read_text(encoding="utf-8")
    assert "us-counties-10m.json" in readme and "uk-constituencies.hexjson" in readme and "ISC" in readme and "MIT" in readme and "3.0.1" in readme
    os.utime(copied, (1_000_000_000, 1_000_000_000))
    again = PL.build(sources, ledger, docs)
    assert again["us"]["map_rewritten"] is False and copied.stat().st_mtime == 1_000_000_000
    assert PL.main(["--sources", str(tmp_path / "nothing-here"), "--ledger", str(tmp_path / "l2"), "--docs", str(tmp_path / "d2")]) == 1


# ================================================================ the real output (skipped until it exists)

PLACES = ROOT / "ledger" / "places"
MAPS = ROOT / "docs" / "topojson"
built = pytest.mark.skipif(not (PLACES / "us_counties.jsonl").is_file() or not (PLACES / "uk_constituencies.jsonl").is_file(),
                           reason="ledger/places has not been built yet")


@pytest.fixture(scope="module")
def counties():
    return read_jsonl(PLACES / "us_counties.jsonl")


@built
def test_real_states():
    states = read_json(PLACES / "us_states.json")
    assert [(s["code"], s["fips"], s["name"]) for s in states] == PL.US_STATES
    assert all(set(s) == {"code", "fips", "name"} for s in states)


@built
def test_real_counties_shape(counties):
    fips = [c["fips"] for c in counties]
    assert fips == sorted(fips) and len(set(fips)) == len(fips) and 3100 <= len(fips) <= 3300
    for c in counties:
        assert re.fullmatch(r"\d{5}", c["fips"]) and c["name"] and PL.STATE_OF_FIPS[c["fips"][:2]] == c["state"], c
        assert set(c) <= {"fips", "name", "state", "pres", "cds", "sldu", "sldl"}, c
        for year, v in c.get("pres", {}).items():
            assert year in ("2016", "2020", "2024") and set(v) == {"D", "R", "total"}, c
            assert all(isinstance(n, int) and n >= 0 for n in v.values()) and 0 < v["total"] >= v["D"] + v["R"], c
        assert "pres" not in c or c["pres"], c
    per_state = Counter(c["state"] for c in counties)
    assert per_state["TX"] == 254 and per_state["DE"] == 3 and per_state["DC"] == 1 and set(per_state) == set(PL.STATE_NAME)


@built
def test_real_county_results_were_not_forced(counties):
    by = {c["fips"]: c for c in counties}
    assert by["01001"]["name"] == "Autauga County" and by["01001"]["pres"]["2020"] == {"D": 7503, "R": 19838, "total": 27770}
    assert by["48453"]["name"] == "Travis County" and set(by["48453"]["pres"]) == {"2016", "2020", "2024"}
    assert (by["51059"]["name"], by["51600"]["name"]) == ("Fairfax County", "Fairfax city")
    # No two counties of a state may carry the same result in a year: that is the mark of a statewide
    # total pasted onto every county, which is how the 2016 file reports Alaska.
    for year in ("2016", "2020", "2024"):
        seen = Counter((c["state"], tuple(c["pres"][year].values())) for c in counties if year in c.get("pres", {}) and c["pres"][year]["total"] > 20000)
        assert not [k for k, n in seen.items() if n > 1], year
    # Alaska is reported by state house district, never by borough, in all three files.
    assert not any("pres" in c for c in counties if c["state"] == "AK")
    # DC in 2024 is reported by ward, and ward 1 has the District's own code: it must not be taken for the whole District.
    dc = by["11001"]["pres"]
    assert dc["2020"]["total"] == 344356 and ("2024" not in dc or dc["2024"]["total"] > 200000)
    # Connecticut in 2024 is reported by planning region; the base map still has the eight old counties.
    assert all("2024" not in c.get("pres", {}) for c in counties if c["state"] == "CT")
    assert "2016" not in by["46102"].get("pres", {})                                               # Oglala Lakota: 2016 row has the old code 46113
    # the totals that were attached stay close to the national vote (most of what is missing is Alaska)
    for year, low, high in (("2016", 125e6, 140e6), ("2020", 150e6, 160e6), ("2024", 148e6, 158e6)):
        assert low < sum(c["pres"][year]["total"] for c in counties if year in c.get("pres", {})) < high, year


@built
def test_real_constituencies_and_their_hex_layout():
    seats = read_jsonl(PLACES / "uk_constituencies.jsonl")
    assert len(seats) == 650 and len({s["gss"] for s in seats}) == 650 and len({s["name"] for s in seats}) == 650
    assert [s["gss"] for s in seats] == sorted(s["gss"] for s in seats)
    assert Counter(s["nation"] for s in seats) == {"England": 543, "Scotland": 57, "Wales": 32, "Northern Ireland": 18}
    for s in seats:
        assert set(s) == {"gss", "name", "nation", "region"} and PL.GSS.match(s["gss"]) and s["region"], s
        assert PL.NATION_OF_GSS_LETTER[s["gss"][0]] == s["nation"], s                              # the code and the table agree
    assert len({s["region"] for s in seats if s["nation"] == "England"}) == 9
    layout = json.loads((MAPS / "uk-constituencies.hexjson").read_text(encoding="utf-8"))
    hexes = layout["hexes"]
    assert set(hexes) == {s["gss"] for s in seats}
    assert all(isinstance(h["q"], int) and isinstance(h["r"], int) for h in hexes.values())
    assert len({(h["q"], h["r"]) for h in hexes.values()}) == 650                                  # no two seats share a hexagon
    names = {s["gss"]: s["name"] for s in seats}
    assert all(h.get("n") == names[k] for k, h in hexes.items())


@built
def test_real_map_file_matches_the_county_and_state_lists(counties):
    topo = json.loads((MAPS / "us-counties-10m.json").read_text(encoding="utf-8"))
    assert {"counties", "states"} <= set(topo["objects"])
    assert {g["id"] for g in topo["objects"]["counties"]["geometries"]} == {c["fips"] for c in counties}
    assert {g["id"] for g in topo["objects"]["states"]["geometries"]} == set(PL.STATE_OF_FIPS)
    readme = (MAPS / "README.md").read_text(encoding="utf-8")
    assert "us-counties-10m.json" in readme and "uk-constituencies.hexjson" in readme and "ISC" in readme and "MIT" in readme


@built
def test_real_sitting_mps_sit_for_listed_constituencies():
    people = ROOT / "ledger" / "people" / "uk-commons.jsonl"
    if not people.is_file():
        pytest.skip("ledger/people has not been built yet")
    sys.path.insert(0, str(ROOT / "pipeline"))
    from people import place_key
    seats = {place_key(s["name"]): s for s in read_jsonl(PLACES / "uk_constituencies.jsonl")}
    for p in read_jsonl(people):
        if p["current"]:
            assert place_key(p["district"]) in seats, p["district"]
            assert seats[place_key(p["district"])]["nation"] == p["area"], p["id"]

#!/usr/bin/env python3
"""Places: US states and counties, UK constituencies, and the two map files the pages draw.

    python pipeline/places.py --sources <dir> [--ledger ledger] [--docs docs] [--census]

Reads data that was cloned from GitHub (and the us-atlas npm package) into <dir> and writes

    ledger/places/us_states.json          [{code, fips, name}]  50 states, DC and five territories
    ledger/places/us_counties.jsonl       {fips, name, state, pres?, cds?, sldu?, sldl?}
    ledger/places/uk_constituencies.jsonl {gss, name, nation, region}  the 650 seats used since 2024
    docs/topojson/us-counties-10m.json    county and state shapes (copied from us-atlas)
    docs/topojson/uk-constituencies.hexjson   one hexagon per constituency (copied from hexmaps)
    docs/topojson/README.md               where the two map files came from, and their licences

Rules this file keeps:
  * A county result is attached only when the FIPS code is in the base map AND the county name in
    the results file agrees with the name in the base map. Everything else is counted and printed,
    never forced. (Alaska is reported by state house district, DC in 2024 by ward, Connecticut in
    2024 by planning region: none of those are counties in the base map, and some of their made-up
    codes collide with real county codes, which is why the name is checked as well.)
  * A county the results do not cover has no `pres` block. A year they do not cover is left out.
  * `cds`, `sldu` and `sldl` (the districts that overlap a county) are only fetched with --census.
    A run that does not fetch them, or cannot, keeps the lists already in the ledger.
  * The two map files are committed to the repository, so they are rewritten only if they changed.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # lets tests and other scripts import this file

from common import LEDGER, ROOT, clean, read_jsonl, write_json, write_jsonl  # noqa: E402

# ---------------------------------------------------------------- fixed facts

# (postal code, FIPS code, name) for the 50 states, the federal district and the five territories
# that send a delegate to the House. These are the ANSI/USPS standard codes; build() checks the
# FIPS codes and names against the base map and says so if they ever disagree.
US_STATES = [
    ("AL", "01", "Alabama"), ("AK", "02", "Alaska"), ("AZ", "04", "Arizona"), ("AR", "05", "Arkansas"),
    ("CA", "06", "California"), ("CO", "08", "Colorado"), ("CT", "09", "Connecticut"), ("DE", "10", "Delaware"),
    ("DC", "11", "District of Columbia"), ("FL", "12", "Florida"), ("GA", "13", "Georgia"), ("HI", "15", "Hawaii"),
    ("ID", "16", "Idaho"), ("IL", "17", "Illinois"), ("IN", "18", "Indiana"), ("IA", "19", "Iowa"),
    ("KS", "20", "Kansas"), ("KY", "21", "Kentucky"), ("LA", "22", "Louisiana"), ("ME", "23", "Maine"),
    ("MD", "24", "Maryland"), ("MA", "25", "Massachusetts"), ("MI", "26", "Michigan"), ("MN", "27", "Minnesota"),
    ("MS", "28", "Mississippi"), ("MO", "29", "Missouri"), ("MT", "30", "Montana"), ("NE", "31", "Nebraska"),
    ("NV", "32", "Nevada"), ("NH", "33", "New Hampshire"), ("NJ", "34", "New Jersey"), ("NM", "35", "New Mexico"),
    ("NY", "36", "New York"), ("NC", "37", "North Carolina"), ("ND", "38", "North Dakota"), ("OH", "39", "Ohio"),
    ("OK", "40", "Oklahoma"), ("OR", "41", "Oregon"), ("PA", "42", "Pennsylvania"), ("RI", "44", "Rhode Island"),
    ("SC", "45", "South Carolina"), ("SD", "46", "South Dakota"), ("TN", "47", "Tennessee"), ("TX", "48", "Texas"),
    ("UT", "49", "Utah"), ("VT", "50", "Vermont"), ("VA", "51", "Virginia"), ("WA", "53", "Washington"),
    ("WV", "54", "West Virginia"), ("WI", "55", "Wisconsin"), ("WY", "56", "Wyoming"),
    ("AS", "60", "American Samoa"), ("GU", "66", "Guam"), ("MP", "69", "Northern Mariana Islands"),
    ("PR", "72", "Puerto Rico"), ("VI", "78", "U.S. Virgin Islands"),
]
STATE_NAME = {code: name for code, _, name in US_STATES}
STATE_OF_FIPS = {fips: code for code, fips, _ in US_STATES}
# The base map spells two territories out in full. Both spellings mean the same place.
LONG_STATE_NAMES = {"Commonwealth of the Northern Mariana Islands": "Northern Mariana Islands",
                    "United States Virgin Islands": "U.S. Virgin Islands"}

UK_NATIONS = ["England", "Scotland", "Wales", "Northern Ireland"]
# GSS codes begin with the letter of the nation that issued them (ONS coding rule).
NATION_OF_GSS_LETTER = {"E": "England", "S": "Scotland", "W": "Wales", "N": "Northern Ireland"}
GSS = re.compile(r"^[ESWN]\d{8}$")

PRES_FILES = {  # year -> (file name in the results repository, FIPS column)
    "2016": ("2016_US_County_Level_Presidential_Results.csv", "combined_fips"),
    "2020": ("2020_US_County_Level_Presidential_Results.csv", "county_fips"),
    "2024": ("2024_US_County_Level_Presidential_Results.csv", "county_fips"),
}

# US Census "relationship files": which districts overlap each 2020 county. Only used with --census.
CENSUS_BASE = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/cd-sld/"
CENSUS_FILES = {"cds": "tab20_cd11920_county20_natl.txt",       # 119th Congress districts
                "sldu": "tab20_sldu202420_county20_natl.txt",   # state senate districts, 2024
                "sldl": "tab20_sldl202420_county20_natl.txt"}   # state house districts, 2024

ASSET_README = """# Map files in this folder

These two files are copied, unchanged, from other people's work by `pipeline/places.py`.
They are rewritten only when the source file changes.

| File | What it is | Source | Licence |
|---|---|---|---|
| `us-counties-10m.json` | TopoJSON of US counties, states and the national outline (objects `counties`, `states`, `nation`). County ids are five-digit FIPS codes, state ids two-digit FIPS codes. | `counties-10m.json` from the npm package [us-atlas](https://github.com/topojson/us-atlas) version {atlas_version}, which redistributes the US Census Bureau's 2017 cartographic boundary files. | ISC, copyright 2013-2019 Michael Bostock. The Census Bureau shapes themselves are in the public domain. |
| `uk-constituencies.hexjson` | One hexagon for each of the 650 UK Parliament constituencies used since the July 2024 general election, keyed by GSS code, with `q` and `r` grid positions (layout `odd-r`). | `maps/uk-constituencies-2023.hexjson` from [odileeds/hexmaps](https://github.com/odileeds/hexmaps) by Open Innovations. The layout follows the 2023 design by Philip Brown and Alasdair Rae (Automatic Knowledge). | MIT, copyright 2017- Open Innovations. |

The county shapes are the 2017 set: Connecticut is drawn as its eight former counties, not the
planning regions used since 2022, and Alaska has the Valdez-Cordova Census Area, which was split in 2019.
"""


# ---------------------------------------------------------------- small helpers

def find_file(sources: Path, *candidates: str, pattern: str = "") -> Path | None:
    """The first of the candidate paths that exists under the sources folder, else the first
    file anywhere under it whose name fits the pattern (clones and npm packs differ in layout)."""
    for c in candidates:
        if (sources / c).is_file():
            return sources / c
    if pattern:
        for found in sorted(sources.glob(pattern)):
            if found.is_file():
                return found
    return None


def county_key(name: str) -> str:
    """Compare county names without accents, case, punctuation or the word that says what kind
    of place it is ("Travis County" and "Travis" are the same county)."""
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"\b(county|parish|city and borough|borough|census area|municipality|municipio|city)\b", " ", s)
    return re.sub(r"[^a-z]+", "", s)


def fips5(value) -> str:
    """'1001', '01001' and '1001.0' are all county 01001. Anything else is not a county code."""
    s = str(value or "").strip()
    if re.fullmatch(r"\d+\.0", s):
        s = s[:-2]
    return s.zfill(5) if re.fullmatch(r"\d{1,5}", s) else ""


def whole(value) -> int | None:
    """A vote count as a whole number, or None if the cell is not one."""
    try:
        f = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return int(f) if f >= 0 and f == int(f) else None


def copy_if_changed(src: Path, dst: Path) -> bool:
    """Copy a file byte for byte, but leave the copy alone if it is already identical."""
    data = src.read_bytes()
    if dst.is_file() and dst.read_bytes() == data:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(dst)
    return True


def write_text_if_changed(dst: Path, text: str) -> bool:
    if dst.is_file() and dst.read_text(encoding="utf-8") == text:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text, encoding="utf-8")
    return True


# ---------------------------------------------------------------- United States

def read_base_map(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    """County names by five-digit FIPS and state names by two-digit FIPS, from the us-atlas file."""
    topo = json.loads(path.read_text(encoding="utf-8"))
    counties = {str(g["id"]): clean(g["properties"]["name"]) for g in topo["objects"]["counties"]["geometries"]}
    states = {str(g["id"]): clean(g["properties"]["name"]) for g in topo["objects"]["states"]["geometries"]}
    return counties, states


def us_states(map_states: dict[str, str]) -> tuple[list[dict], list[str]]:
    """The list of states, with a note for anything the base map and the fixed table disagree on."""
    notes = []
    for code, fips, name in US_STATES:
        drawn = map_states.get(fips)
        if drawn is None:
            notes.append(f"{code} ({fips}) is not in the base map")
        elif LONG_STATE_NAMES.get(drawn, drawn) != name:
            notes.append(f"{code} ({fips}) is called {drawn!r} in the base map")
    for fips in sorted(set(map_states) - set(STATE_OF_FIPS)):
        notes.append(f"the base map has a state {fips} ({map_states[fips]}) that is not in the table")
    return [{"code": code, "fips": fips, "name": name} for code, fips, name in US_STATES], notes


def read_results(repo: Path, year: str, map_counties: dict[str, str]) -> tuple[dict[str, dict], list[dict]]:
    """One year's presidential results that can be tied to a county in the base map.

    Returns ({fips: {"name", "D", "R", "total"}}, [rows that were left out, each with the reason]).
    """
    file_name, fips_col = PRES_FILES[year]
    kept: dict[str, dict] = {}
    left_out: list[dict] = []
    seen: Counter = Counter()
    with (repo / file_name).open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        seen[fips5(row.get(fips_col))] += 1
    for row in rows:
        fips = fips5(row.get(fips_col))
        name = clean(row.get("county_name"))
        state = STATE_OF_FIPS.get(fips[:2], "") or clean(row.get("state_abbr") or row.get("state_name"))
        d, r, total = whole(row.get("votes_dem")), whole(row.get("votes_gop")), whole(row.get("total_votes"))
        if not fips:
            why = "no usable FIPS code"
        elif seen[fips] > 1:
            why = "the same FIPS code appears on more than one row"
        elif fips not in map_counties:
            why = "FIPS code is not a county in the base map"
        elif county_key(name) != county_key(map_counties[fips]):
            why = f"FIPS code belongs to {map_counties[fips]!r} in the base map"
        elif d is None or r is None or total is None or d + r > total or total == 0:
            why = "vote counts are missing or do not add up"
        else:
            kept[fips] = {"name": name, "D": d, "R": r, "total": total}
            continue
        left_out.append({"year": year, "fips": fips, "name": name, "state": state, "why": why})
    return kept, left_out


def census_overlaps(http=None, base: str = CENSUS_BASE) -> tuple[dict[str, dict[str, list[str]]], set[str], list[str]]:
    """Districts that overlap each county, from the US Census relationship files.

    NOT TESTED AGAINST THE LIVE FILES: census.gov could not be reached where this was written.
    The file names and the column names were read from the live files in a separate audit on
    24 December 2026, but this code has only ever run on made-up samples. Columns are found by
    name, so a change of order cannot mislabel anything. The codes for a single statewide seat
    (00), a delegate (98) and land in no district (ZZ) are the Census Bureau's usual ones and have
    not been checked against the files. If a file cannot be fetched, or does not have the columns
    expected, that field is left as it was.

    Returns ({county fips: {"cds": ["TX-10"], "sldu": ["14"], "sldl": ["46"]}},
             {the fields that were read successfully}, [notes on what failed]).
    """
    from common import Http  # imported here so a plain run never needs the network

    http = http or Http(min_delay=1.0, timeout=90)
    out: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    read_ok: set[str] = set()
    notes = []
    for field, file_name in CENSUS_FILES.items():
        try:
            lines = http.text(base + file_name).splitlines()
            head = [h.strip().upper() for h in lines[0].lstrip("\ufeff").split("|")]
            prefix = {"cds": "GEOID_CD", "sldu": "GEOID_SLDU", "sldl": "GEOID_SLDL"}[field]
            district_col = next(i for i, h in enumerate(head) if h.startswith(prefix))
            county_col = next(i for i, h in enumerate(head) if h.startswith("GEOID_COUNTY"))
            land_col = head.index("AREALAND_PART") if "AREALAND_PART" in head else None
            n = 0
            for line in lines[1:]:
                cells = line.split("|")
                if len(cells) != len(head):
                    continue
                county, district = cells[county_col].strip(), cells[district_col].strip()
                if not re.fullmatch(r"\d{5}", county) or district[:2] != county[:2]:
                    continue
                if land_col is not None and whole(cells[land_col]) == 0:
                    continue                      # the two only meet over water
                label = district_label(field, district)
                if label:
                    out[county][field].add(label)
                    n += 1
            if n == 0:
                raise ValueError("no usable rows")
            read_ok.add(field)
        except Exception as e:  # noqa: BLE001 - an optional extra must never stop the run
            for county in out.values():
                county.pop(field, None)
            notes.append(f"{file_name}: {type(e).__name__}: {e}"[:300])
    overlaps = {c: {k: sorted(v, key=_district_order) for k, v in d.items() if v} for c, d in out.items()}
    return {c: d for c, d in overlaps.items() if d}, read_ok, notes


def district_label(field: str, geoid: str) -> str:
    """'4821' -> 'TX-21', '0200' -> 'AK-AL' (at large), '48014' -> '14'. '' if it is not a district."""
    state = STATE_OF_FIPS.get(geoid[:2], "")
    code = geoid[2:]
    if not state or not code or set(code) == {"Z"}:      # ZZ / ZZZ marks land in no district
        return ""
    if field == "cds":
        if code in ("00", "98"):                           # one seat for the whole state, or a delegate
            return f"{state}-AL"
        return f"{state}-{int(code)}" if code.isdigit() else ""
    return str(int(code)) if code.isdigit() else code


def _district_order(label: str):
    m = re.search(r"(\d+)$", label)
    return (label[: m.start()] if m else label, int(m.group(1)) if m else -1)


def us_counties(map_counties: dict[str, str], results_repo: Path | None, overlaps: dict | None = None,
                read_ok: set[str] = frozenset(), previous: list[dict] | None = None) -> tuple[list[dict], dict]:
    """One row per county in the base map, with whatever results could be tied to it.

    `overlaps` and `read_ok` are what census_overlaps() returned. A district field that was not
    read this time keeps the value it had in `previous` (the rows already in the ledger), so a
    run without --census, or one where the download failed, does not wipe an earlier one.
    """
    before = {c.get("fips"): c for c in previous or []}
    by_year: dict[str, dict[str, dict]] = {}
    left_out: list[dict] = []
    notes: list[str] = []
    for year in PRES_FILES:
        if results_repo is None or not (results_repo / PRES_FILES[year][0]).is_file():
            notes.append(f"{year}: results file not found")
            continue
        by_year[year], out = read_results(results_repo, year, map_counties)
        left_out += out
    rows = []
    for fips in sorted(map_counties):
        state = STATE_OF_FIPS.get(fips[:2], "")
        if not state:
            notes.append(f"county {fips} is in a state that is not in the table")
            continue
        # The results files give the full legal name ("Travis County", "Alexandria city"), which tells
        # Virginia's cities from its counties. The base map's bare name is the fallback.
        full = next((by_year[y][fips]["name"] for y in ("2020", "2024") if fips in by_year.get(y, {})), "")
        row = {"fips": fips, "name": full or map_counties[fips], "state": state}
        pres = {y: {k: by_year[y][fips][k] for k in ("D", "R", "total")} for y in sorted(by_year) if fips in by_year[y]}
        if pres:
            row["pres"] = pres
        for field in ("cds", "sldu", "sldl"):
            value = (overlaps or {}).get(fips, {}).get(field) if field in read_ok else before.get(fips, {}).get(field)
            if value:
                row[field] = value
        rows.append(row)
    covered = Counter(y for row in rows for y in row.get("pres", {}))
    no_results = Counter(row["state"] for row in rows if "pres" not in row)
    return rows, {"counties": len(rows), "with_results": dict(sorted(covered.items())),
                  "without_any_results": dict(sorted(no_results.items())),
                  "left_out": left_out, "notes": notes}


def summarise_left_out(left_out: list[dict]) -> list[str]:
    """The result rows that were not attached, grouped so the list is short enough to read."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in left_out:
        why = "FIPS code belongs to a differently named county in the base map" if r["why"].startswith("FIPS code belongs") else r["why"]
        groups[(r["year"], r["state"], why)].append(r)
    lines = []
    for (year, state, why), rows in sorted(groups.items()):
        eg = ", ".join(f"{r['fips']} {r['name']}" for r in rows[:3]) + (" …" if len(rows) > 3 else "")
        lines.append(f"{year} {state}: {len(rows)} row(s) not attached ({why}): {eg}")
    return lines


# ---------------------------------------------------------------- United Kingdom

def uk_constituencies(csv_path: Path) -> list[dict]:
    """The 650 constituencies with nation and region, straight from mySociety's table."""
    rows = []
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            gss, nation = clean(r.get("gss_code")), clean(r.get("nation"))
            if not GSS.match(gss) or not clean(r.get("name")):
                raise ValueError(f"constituency row without a GSS code or name: {dict(r)!r}"[:200])
            if nation not in UK_NATIONS:
                raise ValueError(f"{gss}: nation {nation!r} is not one of the four")
            rows.append({"gss": gss, "name": clean(r["name"]), "nation": nation, "region": clean(r.get("region"))})
    if len({r["gss"] for r in rows}) != len(rows):
        raise ValueError("a GSS code appears twice in the constituencies file")
    return sorted(rows, key=lambda r: r["gss"])


def find_hex_layout(sources: Path, gss_codes: set[str]) -> Path:
    """The hex layout whose hexagons are exactly these constituencies, each with a q and an r."""
    tried = []
    candidates = [sources / "hexmaps" / "maps" / "uk-constituencies-2023.hexjson",
                  sources / "oi-constituencies" / "uk-constituencies-2024.hexjson"]
    candidates += [p for p in sorted(sources.glob("**/uk-constituencies-20*.hexjson")) if p not in candidates]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            hexes = json.loads(path.read_text(encoding="utf-8"))["hexes"]
        except (ValueError, KeyError, TypeError):
            tried.append(f"{path.name}: not a hexjson file")
            continue
        whole_numbers = all(isinstance(h.get("q"), int) and isinstance(h.get("r"), int) for h in hexes.values())
        if set(hexes) == gss_codes and whole_numbers and len({(h["q"], h["r"]) for h in hexes.values()}) == len(hexes):
            return path
        tried.append(f"{path.name}: {len(hexes)} hexes, {len(set(hexes) ^ gss_codes)} codes differ from the constituency list")
    raise FileNotFoundError("no hex layout matches the constituency list (" + ("; ".join(tried) or "none found") + ")")


# ---------------------------------------------------------------- run

def build(sources: Path, ledger: Path = LEDGER, docs: Path = ROOT / "docs", census: bool = False) -> dict:
    """Write everything. Each half (US, UK) runs on its own, so one missing source does not stop the other."""
    summary: dict = {"errors": []}
    places = ledger / "places"
    maps = docs / "topojson"
    atlas_version = ""

    try:
        base_map = find_file(sources, "us-atlas/pkg/package/counties-10m.json", "us-atlas/package/counties-10m.json",
                             "us-atlas/counties-10m.json", pattern="us-atlas/**/counties-10m.json")
        if base_map is None:
            raise FileNotFoundError("us-atlas counties-10m.json not found under the sources folder")
        package = json.loads((base_map.parent / "package.json").read_text(encoding="utf-8")) if (base_map.parent / "package.json").is_file() else {}
        atlas_version = str(package.get("version", ""))
        map_counties, map_states = read_base_map(base_map)
        states, state_notes = us_states(map_states)
        results_repo = sources / "US_County_Level_Election_Results_08-24"
        overlaps, read_ok, census_notes = census_overlaps() if census else ({}, set(), [])
        counties, info = us_counties(map_counties, results_repo if results_repo.is_dir() else None, overlaps, read_ok,
                                     previous=read_jsonl(places / "us_counties.jsonl"))
        write_json(places / "us_states.json", states)
        write_jsonl(places / "us_counties.jsonl", counties)
        summary["us"] = {"states": len(states), **{k: v for k, v in info.items() if k != "left_out"},
                         "notes": state_notes + info["notes"] + census_notes,
                         "not_attached": summarise_left_out(info["left_out"]),
                         "districts": {f: sum(1 for c in counties if f in c) for f in ("cds", "sldu", "sldl")},
                         "districts_read_this_run": sorted(read_ok) if census else "not asked for (--census)",
                         "map_rewritten": copy_if_changed(base_map, maps / "us-counties-10m.json")}
    except Exception as e:  # noqa: BLE001
        summary["errors"].append(f"US places: {type(e).__name__}: {e}")

    try:
        table = find_file(sources, "2025-constituencies/parl_constituencies_2025_nogeom.csv",
                          pattern="2025-constituencies/**/parl_constituencies_2025*.csv")
        if table is None:
            raise FileNotFoundError("the 2025 constituencies CSV was not found under the sources folder")
        seats = uk_constituencies(table)
        if len(seats) != 650:
            raise ValueError(f"expected 650 constituencies, the file has {len(seats)}")
        layout = find_hex_layout(sources, {s["gss"] for s in seats})
        write_jsonl(places / "uk_constituencies.jsonl", seats)
        summary["uk"] = {"constituencies": len(seats), "nations": dict(Counter(s["nation"] for s in seats)),
                         "hex_layout": str(layout.relative_to(sources)),
                         "map_rewritten": copy_if_changed(layout, maps / "uk-constituencies.hexjson")}
    except Exception as e:  # noqa: BLE001
        summary["errors"].append(f"UK places: {type(e).__name__}: {e}")

    if (maps / "us-counties-10m.json").is_file() or (maps / "uk-constituencies.hexjson").is_file():
        write_text_if_changed(maps / "README.md", ASSET_README.replace("{atlas_version}", atlas_version or "3"))
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Write the places files and the two map files.")
    ap.add_argument("--sources", required=True, help="folder holding the cloned source repositories")
    ap.add_argument("--ledger", default=str(LEDGER), help="ledger folder (default: ledger)")
    ap.add_argument("--docs", default=str(ROOT / "docs"), help="site folder (default: docs)")
    ap.add_argument("--census", action="store_true",
                    help="also download the US Census county-to-district files (needs census.gov; untested)")
    args = ap.parse_args(argv)
    summary = build(Path(args.sources), Path(args.ledger), Path(args.docs), census=args.census)
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())

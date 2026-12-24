"""Checks people.html and the wide tables on a phone in headless Chrome, on invented data.

    python tests/test_people_page.py

A head of government's page shows two things apart: what they promised in person, and what the party or a minister promised
for the government they led. On a phone every row of a wide table stands as a block: nothing is cut off at the side.
"""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from test_matcher import ROOT, Site  # noqa: E402  (the same server and Chrome options)


def load(site, name):
    return json.loads((site.root / "data" / name).read_text())


def open_page(site, address, ready, phone=False):
    page, errors, _outside = site.page(hook=False)
    if phone:
        page.set_viewport_size({"width": 390, "height": 800})
    page.goto(f"http://127.0.0.1:{site.port}/{address}", wait_until="networkidle")
    page.wait_for_selector(ready)
    return page, errors


def check_a_leaders_page(site):
    promises = load(site, "promises.json")["promises"]
    gov = next(g for g in reversed(load(site, "meta.json")["governments"]) if any(p["gov"] == g["key"] and p.get("person_id") != g["leader_id"] for p in promises))
    own = [p for p in promises if p.get("person_id") == gov["leader_id"]]
    others = [p for p in promises if p["gov"] == gov["key"] and p.get("person_id") != gov["leader_id"]]
    page, errors = open_page(site, f"people.html?id={gov['leader_id']}", "#prgov table")
    tiles = page.inner_text("#ptiles")
    assert f"{len(own)}\npromises made in person" in tiles and f"{len(others)}\nmore promises for the government they led" in tiles, tiles
    led = page.inner_text("#prgov")
    assert gov["label"] in led and "in person" in led and f"Of {len(others)} such promise" in led and others[0]["made_by"] in led
    assert not {p["title"] for p in own} & set(page.locator("#prgov tbody button").all_inner_texts())
    page.click("#prgov tbody button >> nth=0")                                    # a row opens its record
    assert page.locator(".drawer.open h2").inner_text() in {p["title"] for p in others}
    assert not errors, errors
    page.context.close()


def check_somebody_who_led_nothing(site):
    leaders = {g["leader_id"] for g in load(site, "meta.json")["governments"]}
    someone = next(p["person_id"] for p in load(site, "promises.json")["promises"] if p.get("person_id") and p["person_id"] not in leaders)
    page, errors = open_page(site, f"people.html?id={someone}", "#prown table")
    assert "promises on record" in page.inner_text("#ptiles") and "government they led" not in page.inner_text("#profile")
    assert not errors, errors
    page.context.close()


def check_tables_on_a_phone(site):
    leader = load(site, "meta.json")["governments"][-1]["leader_id"]
    state = next(p["area"] for p in load(site, "promises.json")["promises"] if p.get("level") == "state" and p.get("area"))
    for address, table in ((f"people.html?id={leader}", "#prown table"), (f"people.html?id={leader}", "#ctable table"), ("index.html", "#results table"), (f"places.html?state={state}", "#sprlist table")):
        page, errors = open_page(site, address, table, phone=True)
        width = page.evaluate("t => { const e = document.querySelector(t); return [e.scrollWidth, e.clientWidth, document.documentElement.scrollWidth, innerWidth, getComputedStyle(e.querySelector('tbody tr')).display]; }", table)
        assert width[0] <= width[1] + 1 and width[2] <= width[3] and width[4] == "flex", (address, table, width)
        assert page.locator(f"{table}[role=table] [role=columnheader]").count() >= 4 and not errors, errors
        page.context.close()


CHECKS = [check_a_leaders_page, check_somebody_who_led_nothing, check_tables_on_a_phone]


def test_people_page():
    site = Site(ROOT)
    try:
        for check in CHECKS:
            check(site)
    finally:
        site.close()


if __name__ == "__main__":
    test_people_page()
    print("ok")

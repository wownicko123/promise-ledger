"""Checks people.html, the wide tables on a phone and the public reaction blocks in headless Chrome, on invented data.

    python tests/test_people_page.py

A head of government's page shows two things apart: what they promised in person, and what the party or a minister promised
for the government they led. On a phone every row of a wide table stands as a block: nothing is cut off at the side.
"""
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from test_matcher import ROOT, Site  # noqa: E402  (the same server and Chrome options)


def load(site, name):
    return json.loads((site.root / "data" / name).read_text())


def open_page(site, address, ready, phone=False, routes=None):
    page, errors, _outside = site.page(hook=False, routes=routes)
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
    assert re.search(r"\bpromises? on record", page.inner_text("#ptiles")) and "government they led" not in page.inner_text("#profile")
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


def check_public_reaction(site):
    """Tone: one bar while there are only a few days, columns you can see after that. Page views: interest, shown apart from tone."""
    leader = load(site, "meta.json")["governments"][-1]["leader_id"]
    talk = load(site, "interviews/index.json")["interviews"][0]["id"]
    few = {"source": "Bluesky", "query": '"Test Name"', "n": 134, "from": "2026-12-23", "to": "2026-12-23", "days": [["2026-12-23", 14, 67, 53]]}
    many = {**few, "n": 1000, "from": "2026-12-01", "to": "2026-12-10", "days": [[f"2026-12-{d:02d}", 10, 40, 50] for d in range(1, 11)]}
    views = {"source": "Wikipedia pageviews", "article": "Test Name (politician)", "days": [[f"2026-12-{d:02d}", 1000 + d] for d in range(1, 11)]}
    both = {**few, "n": 391, "from": "2026-12-09", "to": "2026-12-10", "days": [["2026-12-09", 22, 88, 90], ["2026-12-10", 17, 79, 95]]}

    def served(**parts):
        body = {"model": "m", "updated": "2026-12-24T00:00:00Z", "min_sample": 30, "caveat": "Tone is not opinion.", "people": {}, "interviews": {}, "attention": {}, **parts}
        return {"**/data/reaction.json": lambda route: route.fulfill(json=body)}

    page, errors = open_page(site, f"people.html?id={leader}", "#rlist .share", routes=served(people={leader: [few]}, attention={leader: views}))
    said = page.inner_text("#reaction")
    assert "134 posts read, 23 Dec 2026" in said and "Neutral 67" in said and "At most 200 a day are read" in said and page.locator("#rlist .bars").count() == 0, said
    page.wait_for_selector("#pViews .scatterlayer .trace")
    assert "opened 10,055 times in 10 days, about 1,006 a day" in said and "10 Dec 2026, with 1,010 views" in said, said
    assert page.get_attribute("#rviews h3 + p a", "href") == "https://en.wikipedia.org/wiki/Test_Name_(politician)" and not errors, errors
    page.context.close()

    page, errors = open_page(site, f"people.html?id={leader}", "#rlist .barlayer .point path", routes=served(people={leader: [many]}))
    width = page.evaluate("[...document.querySelectorAll('#rlist .barlayer .point path')].map(p => p.getBoundingClientRect().width)")
    assert len(width) == 30 and min(width) > 20 and page.locator("#rlist .share").count() == 0 and page.locator("#rviews").is_hidden(), width
    page.context.close()

    page, errors = open_page(site, f"people.html?id={leader}", "#pViews .scatterlayer .trace", routes=served(attention={leader: views}))
    assert page.locator("#rcaveat").is_hidden() and "Tone was labelled" not in page.inner_text("#reaction") and not errors, errors
    page.context.close()

    page, errors = open_page(site, f"interviews.html?id={talk}", "#readout .rx .share", routes=served(interviews={talk: [both]}))
    said = page.inner_text("#readout .r-rx")
    assert "391 posts read, 9 Dec 2026 to 10 Dec 2026" in said and "mention Test Name by name, on the day of the interview and the day after" in said and "47%" in said, said
    assert not errors, errors
    page.context.close()
    page, errors = open_page(site, f"interviews.html?id={talk}", "#readout .r-rx", routes=served())
    assert "not collected" in page.inner_text("#readout .r-rx") and not errors, errors
    page.context.close()


CHECKS = [check_a_leaders_page, check_somebody_who_led_nothing, check_tables_on_a_phone, check_public_reaction]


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

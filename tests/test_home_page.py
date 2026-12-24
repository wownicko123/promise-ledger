"""Checks the time player on index.html in headless Chrome, on invented data.

    python tests/test_home_page.py

The ledger's own assessments began in December 2026. For the months before that a promise is shown with the status it was
first given, from the month it was made, and the page says so. Movements are drawn only once a status has really changed.
"""
import copy
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from test_matcher import ROOT, Site  # noqa: E402  (the same server and Chrome options)

def open_home(site, promises, summaries=None):
    page, errors, _outside = site.page(hook=False, routes={"**/data/promises.json": lambda route: route.fulfill(json={"promises": promises}),
                                                           "**/data/summaries.json": lambda route: route.fulfill(json={"people": {}, "places": {}, "governments": summaries or {}})})
    page.goto(f"http://127.0.0.1:{site.port}/index.html", wait_until="networkidle")
    page.wait_for_selector("#walls .wallrow")
    return page, errors


def go_to(page, year, month):
    page.evaluate("m => { const s = document.getElementById('scrub'); s.value = m; s.dispatchEvent(new Event('input', { bubbles: true })); s.dispatchEvent(new Event('change', { bubbles: true })); }", year * 12 + month - 1)
    page.wait_for_function("t => document.getElementById('playmonth').textContent.endsWith(t)", arg=str(year))


def national(promises, by=None):
    return [p for p in promises if p["level"] == "national" and (by is None or p["made_on"] <= by)]


def check_the_past_shows_how_promises_turned_out(site, promises):
    page, errors = open_home(site, promises)
    page.wait_for_function("document.getElementById('k-walls').textContent.length > 20")
    assert f"The ledger holds {len(national(promises))} promises in view" in page.inner_text("#k-walls")
    go_to(page, 2020, 6)
    made = national(promises, "2020-06-31")
    kept = sum(p["status"] == "kept" for p in made)
    said = page.inner_text("#k-walls").split("\n")[-1]
    assert said.startswith(f"Of the promises made by Jun 2020, the ledger holds {len(made)} promises in view") and f": {kept} kept (" in said, said
    assert "how it turned out, not how it stood then" in page.inner_text("#promises") and "first given" in page.inner_text("#journeys")
    page.locator("#pFlow").scroll_into_view_if_needed()
    page.wait_for_function("(document.getElementById('k-pFlow').textContent || '').includes('Jun 2020')")
    assert f"{len(made)} promises in view were made by Jun 2020" in page.inner_text("#k-pFlow") and f": {kept} kept," in page.inner_text("#k-pFlow")
    page.wait_for_function("document.getElementById('changes').textContent.includes('had been given a status by Jun 2020')")
    assert not errors, errors
    page.context.close()


def check_a_governments_summary_shows_only_for_its_whole_list(site, promises):
    gov = next(p["gov"] for p in promises if p["level"] == "national" and p["gov"])
    page, errors = open_home(site, promises, {gov: {"text": "Invented summary <b>of a list</b>.", "model": "invented-model", "generated": "2026-12-20T00:00:00Z", "reviewed": False}})
    page.wait_for_selector(".gsum")
    assert page.locator(".gsum").count() == 1 and page.locator(".gsum p").is_visible()
    said = page.inner_text(".gsum")
    assert "Invented summary <b>of a list</b>." in said and "Not reviewed by a person." in said and "invented-model, 20 Dec 2026" in said, said
    go_to(page, 2020, 6)
    assert not page.locator(".gsum").count() or page.locator(".gsum").first.is_hidden()       # a list cut off in the past is not the one it describes
    page.click("#reset")
    page.wait_for_selector(".gsum p", state="visible")
    page.select_option("#topic", index=1)
    page.wait_for_function("!document.querySelector('.gsum') || getComputedStyle(document.querySelector('.gsum')).display === 'none'")
    assert not errors, errors
    page.context.close()


def check_movements_are_drawn_once_there_are_any(site, promises):
    page, errors = open_home(site, promises)
    page.locator("#journeys").scroll_into_view_if_needed()
    page.wait_for_selector("#changes tbody tr")
    assert page.locator("#nomoves").is_visible() and page.locator("#sankeybox").is_hidden()
    first = page.locator("#changes tbody tr").first.inner_text()
    assert "First status" in first and page.locator("#changes tbody tr").count() == 12
    page.context.close()

    moved = copy.deepcopy(promises)
    p = next(p for p in moved if p["level"] == "national" and p["status"] == "in-progress" and p["rated_by"] == "ai")
    p["status"] = p["ai"]["status"] = "kept"
    last = p["history"][-1]
    p["ai"]["run"] = "2026-12-20"
    p["history"] = [*p["history"], {**last, "date": "2026-12-20", "status": "kept"}]
    page, errors = open_home(site, moved)
    page.locator("#journeys").scroll_into_view_if_needed()
    page.wait_for_selector("#pSankey .sankey-node")
    assert page.locator("#nomoves").is_hidden() and f"1 of {len(national(promises))} promises in view" in page.inner_text("#k-pSankey")
    assert "from in progress at first to kept now: 1 promise" in page.inner_text("#k-pSankey") and not errors, errors
    page.context.close()


def one_assessment_each(promises):
    """The ledger as it is after its first pass: no tracker's ratings, and at most one AI assessment for each promise."""
    out = []
    for p in promises:
        if p["rated_by"] == "tracker":
            continue
        ai = sorted((h for h in p["history"] if h["kind"] == "ai-assessment"), key=lambda h: h["date"])
        rest = [h for h in p["history"] if h["kind"] == "first-seen"]
        out.append({**p, "history": rest + ai[-1:], "status": ai[-1]["status"] if ai and p["rated_by"] == "ai" else p["status"]})
    return out


def test_home_page():
    promises = one_assessment_each(json.loads((pathlib.Path(ROOT) / "data" / "promises.json").read_text())["promises"])
    assert len(promises) > 100 and {p["rated_by"] for p in promises} == {"ai", "none"}
    site = Site(ROOT)
    try:
        check_the_past_shows_how_promises_turned_out(site, promises)
        check_a_governments_summary_shows_only_for_its_whole_list(site, promises)
        check_movements_are_drawn_once_there_are_any(site, promises)
    finally:
        site.close()


if __name__ == "__main__":
    test_home_page()
    print("ok")

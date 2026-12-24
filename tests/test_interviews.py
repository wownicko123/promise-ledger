"""Checks the console on interviews.html in headless Chrome.

    python tests/test_interviews.py [--root tests/preview/site]

Covers: the picker and its search; choosing statements by Next, by a click on the strip and by a click on the
transcript; the ?id=&s= link; an official-figure comparison; a statement with nothing found; the walk-through
(with and without reduced motion); the 390px layout; the empty site in docs/; escaping of everything from the data;
and that nothing is requested from outside the site until "Load the video here" is pressed. Also runs under pytest.
"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from test_matcher import ROOT, Site  # noqa: E402  (the same server and Chrome options)

STATE = """(() => { const r = document.getElementById('readout'); return {
  search: location.search, caption: document.getElementById('stnow').textContent, claim: (r.querySelector('.claim') || {}).textContent || '',
  meter: (r.querySelector('.meter .num') || {}).textContent || '', sigs: [...r.querySelectorAll('.sig')].map(s => [s.querySelector('dt').textContent, s.querySelector('dd').innerText]),
  current: [...document.querySelectorAll('#script .line[aria-current=true]')].map(l => +l.dataset.i), line: (document.getElementById('pStrip').layout.shapes || []).map(s => s.x0) }; })()"""


def load(site, name):
    return json.loads((site.root / "data" / name).read_text())


def open_page(site, query="", **kw):
    page, errors, outside = site.page(hook=False, **kw)
    if query:
        page.goto(f"http://127.0.0.1:{site.port}/interviews.html{query}", wait_until="networkidle")
    # settled: no interviews at all, or the chosen one is drawn, or it is reported missing
    page.wait_for_function("""() => { const g = id => document.getElementById(id);
        return (g('cards').querySelector('.empty') && g('desk').hidden) || !g('ivmissing').hidden || (g('pStrip').layout && g('stnow').textContent); }""")
    page.wait_for_timeout(200)
    return page, errors, outside


def state(page):
    return page.evaluate(STATE)


def check_picker(site):
    index = load(site, "interviews/index.json")["interviews"]
    newest = sorted(index, key=lambda v: v["date"], reverse=True)
    page, errors, outside = open_page(site)
    ids = page.evaluate("[...document.querySelectorAll('#cards .card')].map(c => c.dataset.id)")
    assert [v["date"] for v in newest] == [next(x["date"] for x in index if x["id"] == i) for i in ids], "cards are not newest first"
    assert page.get_attribute(f"#cards .card[data-id='{ids[0]}']", "aria-pressed") == "true"
    assert f"id={ids[0]}" in page.evaluate("location.search")
    card = page.inner_text(f"#cards .card[data-id='{ids[0]}']")
    v = newest[0]
    assert v["title"] in card and v["outlet"] in card and f"{v['checked']} of {v['statements']} statements checked" in card, card
    assert page.locator("#cards .card .share").count() == len(ids)
    # search narrows the cards; a search with no hit says so
    name = newest[-1]["speakers"][-1]["name"]
    page.fill("#q", name.split()[-1])
    assert page.locator("#cards .card").count() >= 1 and all(name.split()[-1].lower() in t.lower() for t in page.locator("#cards .card").all_inner_texts())
    page.fill("#q", "zzzz-no-such-interview")
    assert "No checked interview matches" in page.inner_text("#cards")
    page.fill("#q", "")
    # choosing another card loads its file and rewrites the link
    page.click(f"#cards .card[data-id='{ids[2]}']")
    page.wait_for_function(f"location.search.includes('{ids[2]}') && document.getElementById('ivtitle').textContent.length > 0")
    other = load(site, f"interviews/{ids[2]}.json")
    assert page.inner_text("#ivtitle") == other["title"]
    assert not errors, errors
    assert not outside, outside
    page.context.close()


def check_selecting(site):
    index = load(site, "interviews/index.json")["interviews"]
    iv = load(site, "interviews/iv_invented04.json") if any(v["id"] == "iv_invented04" for v in index) else load(site, f"interviews/{index[0]['id']}.json")
    checked = [s for s in iv["statements"] if s["checkworthy"]]
    page, errors, outside = open_page(site, f"?id={iv['id']}")
    a = state(page)
    assert a["caption"] == checked[0]["text"] and checked[0]["text"] in a["claim"], a
    assert a["search"] == f"?id={iv['id']}&s={checked[0]['i']}" and a["current"] == [checked[0]["i"]]
    assert page.is_disabled("#prev") and not page.is_disabled("#next")
    # Next
    page.click("#next")
    b = state(page)
    assert b["caption"] == checked[1]["text"] and b["search"].endswith(f"&s={checked[1]['i']}") and b["current"] == [checked[1]["i"]]
    assert b["line"] == [checked[1]["t"]], "the gold line did not move with the statement"
    assert page.get_attribute("#stnow", "aria-live") == "polite"
    # a click on a mark in the strip
    target = checked[6]
    box = page.evaluate("""i => { const g = document.getElementById('pStrip'), L = g._fullLayout, r = g.getBoundingClientRect();
        for (const t of g.data) for (let k = 0; k < (t.customdata || []).length; k++) if (t.customdata[k][0] === i) return {x: r.left + L._size.l + L.xaxis.l2p(t.x[k]), y: r.top + L._size.t + L.yaxis.l2p(t.y[k])};
        return null; }""", target["i"])
    page.locator("#pStrip").scroll_into_view_if_needed()
    box = page.evaluate("""i => { const g = document.getElementById('pStrip'), L = g._fullLayout, r = g.getBoundingClientRect();
        for (const t of g.data) for (let k = 0; k < (t.customdata || []).length; k++) if (t.customdata[k][0] === i) return {x: r.left + L._size.l + L.xaxis.l2p(t.x[k]), y: r.top + L._size.t + L.yaxis.l2p(t.y[k])};
        return null; }""", target["i"])
    page.mouse.move(box["x"], box["y"])
    page.wait_for_timeout(150)
    hover = page.evaluate("[...document.querySelectorAll('#pStrip .hoverlayer text')].map(t => t.textContent).join(' | ')")
    assert target["text"][:20] in hover, hover
    page.mouse.click(box["x"], box["y"])
    page.wait_for_timeout(200)
    c = state(page)
    assert c["caption"] == target["text"] and c["search"].endswith(f"&s={target['i']}"), c
    # a click on a transcript line: selects it, brings the console into view and moves focus to the stage
    last = checked[-1]
    page.click(f"#script .line.checked[data-i='{last['i']}']")
    page.wait_for_timeout(300)
    d = state(page)
    assert d["caption"] == last["text"] and d["current"] == [last["i"]] and page.is_disabled("#next")
    assert page.evaluate("document.activeElement.id") == "stage"
    assert page.evaluate("document.getElementById('desk').getBoundingClientRect().top") < 400
    # the keyboard reaches a transcript line too
    page.focus(f"#script .line.checked[data-i='{checked[2]['i']}']")
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    assert state(page)["caption"] == checked[2]["text"]
    # the filter keeps only one finding
    page.click("#statements .seg button[data-v='contradicted']")
    n = sum(1 for s in checked if s.get("ai") and s["ai"]["verdict"] == "contradicted")
    assert page.locator("#script .line").count() == n, (page.locator("#script .line").count(), n)
    # the table twin lists every statement
    page.click("#pStrip-tv .tv")
    assert page.locator("#pStrip-tv tbody tr").count() == len(iv["statements"])
    assert not errors, errors
    assert not outside, outside
    page.context.close()


def check_signals(site):
    """One statement with an official figure, one with nothing found, one that was not checked, through the ?id=&s= link."""
    index = load(site, "interviews/index.json")["interviews"]
    fig = none = plain = None
    for v in index:
        iv = load(site, f"interviews/{v['id']}.json")
        for s in iv["statements"]:
            ev = (s.get("ai") or {}).get("evidence") or []
            data = [e for e in ev if e["kind"] == "official-data"]
            if not fig and data:
                fig = (iv, s, data[0])
            if not none and s["checkworthy"] and not s.get("matches") and s.get("ai") and not ev:
                none = (iv, s)
            if not plain and not s["checkworthy"]:
                plain = (iv, s)
    assert fig and none and plain, "the preview data lacks one of the cases"

    iv, s, e = fig
    page, errors, outside = open_page(site, f"?id={iv['id']}&s={s['i']}")
    st = state(page)
    assert st["caption"] == s["text"] and st["search"] == f"?id={iv['id']}&s={s['i']}", st
    row = dict(st["sigs"])["Official figures"]
    d = e["data"]
    assert e["title"] in row and "claimed" in row and "published" in row and ("agrees" if d["agrees"] else "differs") in row, row
    assert ("differs" if d["agrees"] else "agrees") not in row, row
    assert page.locator("#readout .duo span i").count() == 2 * len([x for x in s["ai"]["evidence"] if x["kind"] == "official-data"])
    assert page.get_attribute("#readout .fig a", "href") == e["url"]
    ai = dict(st["sigs"])["AI finding"]
    assert "ai-assessed, not reviewed" in ai.lower() and s["ai"]["model"] in ai and s["ai"]["why"] in ai, ai    # the label is upper-cased by its style
    assert s["ai"]["model"] in page.inner_text("#readout .r-head")
    assert st["meter"] == f"{round(100 * s['ai']['confidence'])}%" if s["ai"]["verdict"] != "no-evidence" else True
    tip = page.get_attribute("#readout .meter", "title")
    assert tip == "This number is not a measure of honesty, and it does not say how true the statement is.", tip
    if s["ai"]["verdict"] != "no-evidence":
        # the big number is named for what it is, and the finding it is confidence IN is printed beside it
        assert page.inner_text("#meterlbl").strip().lower() == "ai confidence in its finding"
        assert page.locator("#readout .meter .finding .chip").count() == 1
        assert "confident in its finding" in page.inner_text("#meterwhat")
    assert "Evidence match" not in page.content()
    assert "Tone is reaction. It plays no part in the finding above." in page.inner_text("#readout")
    page.context.close()

    iv, s = none
    page, errors, outside = open_page(site, f"?id={iv['id']}&s={s['i']}")
    st = state(page)
    sig = dict(st["sigs"])
    assert st["caption"] == s["text"] and st["meter"] == "–", st
    assert sig["Fact-checks"] == "none found" and sig["Official figures"] == "none found" and sig["The record"] == "none found", sig
    assert len(st["sigs"]) == 4 and "Not enough evidence found" in sig["AI finding"], sig
    page.context.close()

    iv, s = plain
    page, errors, outside = open_page(site, f"?id={iv['id']}&s={s['i']}")
    st = state(page)
    assert st["caption"] == s["text"] and all("this statement was not checked" in v for _, v in st["sigs"]), st
    assert not errors, errors
    page.context.close()

    # a link to an interview that is not there falls back to the newest and says so
    page, errors, outside = open_page(site, "?id=iv_does_not_exist&s=3")
    assert "not in the ledger" in page.inner_text("#pickernote") and page.inner_text("#stnow")
    assert not errors, errors
    page.context.close()


def check_walk(site):
    index = load(site, "interviews/index.json")["interviews"]
    iv = load(site, f"interviews/{index[0]['id']}.json")
    checked = [s for s in iv["statements"] if s["checkworthy"]]
    # reduced motion: the button has the disabled look and does nothing
    page, errors, outside = open_page(site, f"?id={iv['id']}")
    assert page.get_attribute("#walk", "aria-disabled") == "true" and "reduced motion" in page.get_attribute("#walk", "title")
    page.click("#walk", force=True)           # aria-disabled: Playwright would wait for it otherwise
    page.wait_for_timeout(300)
    assert page.get_attribute("#walk", "aria-pressed") == "false"
    page.context.close()
    # motion allowed: it does not start by itself, steps on, and stops on a key press
    context = site.browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="no-preference")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"http://127.0.0.1:{site.port}/interviews.html?id={iv['id']}", wait_until="networkidle")
    page.wait_for_timeout(5200)
    assert page.inner_text("#stnow") == checked[0]["text"], "the walk-through started by itself"
    assert page.get_attribute("#walk", "aria-disabled") == "false"
    assert page.evaluate("document.getElementById('readout').classList.contains('reveal')")
    page.click("#walk")
    assert page.get_attribute("#walk", "aria-pressed") == "true" and "Stop" in page.inner_text("#walk")
    page.wait_for_timeout(4900)
    assert page.inner_text("#stnow") == checked[1]["text"], "the walk-through did not step on"
    page.wait_for_timeout(4600)
    assert page.inner_text("#stnow") == checked[2]["text"]
    page.keyboard.press("ArrowDown")
    assert page.get_attribute("#walk", "aria-pressed") == "false"
    page.wait_for_timeout(5000)
    assert page.inner_text("#stnow") == checked[2]["text"], "a key press did not stop the walk-through"
    # a click on the button itself stops it as well, and a click elsewhere does too
    page.click("#walk")
    page.click("#walk")
    assert page.get_attribute("#walk", "aria-pressed") == "false"
    page.click("#walk")
    page.mouse.click(5, 300)
    assert page.get_attribute("#walk", "aria-pressed") == "false"
    assert not errors, errors
    context.close()


def check_mobile(site):
    context = site.browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"http://127.0.0.1:{site.port}/interviews.html", wait_until="networkidle")
    page.wait_for_timeout(400)
    tops = page.evaluate("['stage', 'readout', 'pStrip'].map(i => document.getElementById(i).getBoundingClientRect().top)")
    assert tops[0] < tops[1] < tops[2], tops
    over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert over <= 2, f"the page is {over}px wider than a 390px screen"
    wide = page.evaluate("[...document.querySelectorAll('#desk *, #statements *, #check *')].filter(e => e.getBoundingClientRect().right > 392 && getComputedStyle(e).position !== 'absolute' && !e.closest('.plot, .tview, .st-bg')).map(e => e.tagName + '.' + e.className).slice(0, 5)")
    assert not wide, wide
    assert not errors, errors
    context.close()


def check_empty(docs):
    """Before the first run there is nothing to show. (docs/ holds interviews by now, so they are withheld here.)"""
    page, errors, outside = open_page(docs, routes={"**/data/**": lambda route: route.fulfill(status=404, body="")})
    assert "No interviews have been checked yet. They appear here after the first scheduled run." in page.inner_text("#cards")
    assert page.is_hidden("#desk") and page.is_hidden("#statements") and page.is_visible("#check") and page.is_visible("#method")
    assert "github.com/wownicko123/promise-ledger/issues" in page.inner_html("#method")
    assert not errors, errors
    assert not outside, outside
    page.context.close()


def check_video_and_escaping(site):
    """Give one interview a YouTube source and hostile text, by rewriting its file on the way to the page."""
    index = load(site, "interviews/index.json")["interviews"]
    iv = load(site, f"interviews/{index[0]['id']}.json")
    bad = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>'
    iv["source_url"] = "https://www.youtube.com/watch?v=abcDEF12345"
    iv["title"] += bad
    iv["summary"] = bad
    first = next(s for s in iv["statements"] if s["checkworthy"])
    first["text"] += bad
    first["speaker"] = "A & B <i>"
    first["t"] = 83.7
    first["matches"] = [{"claim_id": "c_x", "sim": 0.9, "text": bad, "rating": "false", "rating_label": bad, "checker": bad, "url": "javascript:window.__xss=1", "reviewed_on": "2026-01-02"}]
    first["ai"] = {"verdict": "mixed", "confidence": 0.5, "why": bad, "model": bad, "run": "2026-12-20", "reviewed": False,
                   "evidence": [{"kind": "official", "title": bad, "url": "javascript:window.__xss=1"}, {"kind": "official-data", "title": bad, "url": "https://ok.example/x", "data": {"claimed": -1.5, "published": 2, "unit": bad, "period": "2026-Q3", "tolerance": 0.1, "agrees": False}}]}
    routes = {f"**/data/interviews/{iv['id']}.json": lambda route: route.fulfill(json=iv),
              "https://www.youtube-nocookie.com/**": lambda route: route.fulfill(body="<p>stand-in</p>", content_type="text/html")}
    page, errors, outside = open_page(site, f"?id={iv['id']}", routes=routes)
    assert page.evaluate("window.__xss") is None, "text from the data was run as HTML"
    assert page.locator("#desk img, #desk script, #statements img, #picker img").count() == 0
    assert page.locator("#desk a[href^='javascript'], #statements a[href^='javascript']").count() == 0
    assert bad in page.inner_text("#stnow") and "A & B <i>" in page.inner_text("#stwho")
    page.hover("#pStrip .nsewdrag")          # the hover label takes the same text
    assert "Q3 2026" in page.inner_text("#readout") and "−1.5" in page.inner_text("#readout").replace("-1.5", "−1.5")
    # the source link carries the moment; the video is not fetched until asked for
    assert page.get_attribute("#srcat", "href") == "https://www.youtube.com/watch?v=abcDEF12345&t=83s"
    assert page.inner_text("#srcat") == "Open the source at this moment" and page.is_visible("#loadvid")
    assert page.locator("iframe").count() == 0 and not outside, outside
    page.click("#loadvid")
    page.wait_for_timeout(400)
    assert page.get_attribute("#stvideo iframe", "src") == "https://www.youtube-nocookie.com/embed/abcDEF12345?start=83&rel=0"
    assert outside and all(u.startswith("https://www.youtube-nocookie.com/") for u in outside), outside
    page.click("#next")
    assert page.inner_text("#loadvid") == "Move the video to this moment"
    page.click("#closevid")
    assert page.locator("iframe").count() == 0
    assert page.evaluate("window.__xss") is None
    assert not errors, errors
    page.context.close()

    # youtu.be links take ?t=, and a source that is not YouTube gets the plain link and no video button
    iv["source_url"] = "https://youtu.be/abcDEF12345"
    page, errors, outside = open_page(site, f"?id={iv['id']}", routes=routes)
    assert page.get_attribute("#srcat", "href") == "https://youtu.be/abcDEF12345?t=83s"
    page.context.close()
    iv["source_url"] = "https://example.org/transcript"
    page, errors, outside = open_page(site, f"?id={iv['id']}", routes=routes)
    assert page.get_attribute("#srcat", "href") == "https://example.org/transcript" and page.inner_text("#srcat") == "Open the source" and page.is_hidden("#loadvid")
    page.context.close()


def check_thin_files(site):
    """Optional fields absent, reaction missing, no timestamps, excerpts only, and an interview whose file is missing."""
    index = load(site, "interviews/index.json")
    v = index["interviews"][0]
    thin = {"id": v["id"], "title": v["title"], "licence": "excerpts", "statements": [
        {"text": "A first statement with no fields beyond its text and that it is checkable.", "checkworthy": True},
        {"text": "A second one with a finding but no confidence, model or evidence.", "checkworthy": True, "ai": {"verdict": "supported"}},
        {"text": "A third with a match that carries almost nothing.", "checkworthy": True, "matches": [{"sim": 0.71}], "ai": None}]}
    routes = {f"**/data/interviews/{v['id']}.json": lambda route: route.fulfill(json=thin), "**/data/reaction.json": lambda route: route.fulfill(status=404, body="")}
    page, errors, outside = open_page(site, f"?id={v['id']}", routes=routes)
    st = state(page)
    assert st["caption"] == thin["statements"][0]["text"] and st["meter"] == "–"
    assert "not collected" in page.inner_text("#readout .r-rx")
    assert "Statement number" in page.inner_text("#pStrip") and page.is_hidden("#tonebox")
    assert "Only the statements that were checked are kept here" in page.inner_text("#stmnote")
    page.click("#next")
    assert "Model not named" in page.inner_text("#readout") and state(page)["meter"] == "–"
    page.click("#next")
    assert state(page)["meter"] == "71%" and "none recorded" in dict(state(page)["sigs"])["AI finding"]
    assert not errors, errors
    page.context.close()

    page, errors, outside = open_page(site, f"?id={v['id']}", routes={f"**/data/interviews/{v['id']}.json": lambda route: route.fulfill(status=404, body="")})
    assert "could not be loaded" in page.inner_text("#ivmissing") and page.is_hidden("#deck") and page.is_hidden("#statements") and page.is_visible("#check")
    assert not errors, errors
    page.context.close()


CHECKS = [check_picker, check_selecting, check_signals, check_walk, check_mobile, check_video_and_escaping, check_thin_files]


def test_interviews():
    site = Site(ROOT)
    try:
        for check in CHECKS:
            check(site)
    finally:
        site.close()
    docs = Site("docs")
    try:
        check_empty(docs)
    finally:
        docs.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT)
    a = ap.parse_args()
    site = Site(a.root)
    try:
        for check in CHECKS:
            check(site)
            print("ok ", check.__name__)
    finally:
        site.close()
    docs = Site("docs")
    try:
        check_empty(docs)
        print("ok  check_empty")
    finally:
        docs.close()

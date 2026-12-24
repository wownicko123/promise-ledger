"""Checks "Check a transcript yourself" on interviews.html without the network.

    python tests/test_matcher.py [--root tests/preview/site] [--shot /tmp/iv_matcher.png]

The page's embedder is replaced through its test hook, window.__PL_TEST_EMBED, with one that hands back vectors
copied from the stored index, so the right answers are known in advance. The real model download is not exercised here:
the sandbox cannot reach jsDelivr or Hugging Face. What is covered: sentence splitting, the scoring against the stored
vectors (the index split by year, and the earlier single-file one, each served from whatever the preview holds),
the threshold slider, the download question, and every failure message. Also runs under pytest.
"""
import argparse
import contextlib
import functools
import http.server
import json
import pathlib
import socket
import sys
import threading

from playwright.sync_api import sync_playwright

ROOT = "tests/preview/site"
# The same Chrome as tests/shot.py.
CHROME = "/usr/bin/google-chrome"
ARGS = ["--no-sandbox", "--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--disable-background-networking", "--disable-sync", "--no-first-run", "--disable-component-update"]

# The stand-in embedder. A sentence that names "row N" gets row N of the stored vectors (so that claim must come back first);
# "near row N" gets that row with a little noise; anything else gets a vector unlike every stored one.
HOOK = """
window.__PL_TEST_CALLS = 0;
window.__PL_TEST_EMBED = async sentences => {
  window.__PL_TEST_CALLS++;
  const file = window.__PL_TEST_BIN || 'data/search/claims.bin', dim = 384;
  const bin = new Int8Array(await (await fetch(file)).arrayBuffer());
  return sentences.map(s => {
    const m = /row (\\d+)/.exec(s), v = new Float32Array(dim);
    if (!m) { v[0] = 1; for (let k = 1; k < dim; k++) v[k] = (k % 2 ? 1 : -1) * 1e-3; return v; }
    const r = +m[1], near = /near row/.test(s);
    for (let k = 0; k < dim; k++) v[k] = bin[r * dim + k] / 127 + (near ? Math.sin(k * 12.9898 + r) * 0.03 : 0);
    return v;
  });
};
"""


def serve(root):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k):
            pass

    with contextlib.closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Quiet, directory=root))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


class Site:
    """One served copy of the site and one browser, shared by the checks."""

    def __init__(self, root=ROOT):
        self.root = pathlib.Path(root)
        self.srv, self.port = serve(root)
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(executable_path=CHROME, args=ARGS)

    def close(self):
        self.browser.close()
        self.pw.stop()
        self.srv.shutdown()

    def page(self, hook=True, init="", routes=None, **ctx):
        """A fresh page on interviews.html. Returns (page, errors, outside) where `outside` collects every request that leaves the site."""
        context = self.browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce", **ctx)
        page = context.new_page()
        errors, outside = [], []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: outside.append(r.url) if not r.url.startswith(f"http://127.0.0.1:{self.port}/") and not r.url.startswith("data:") else None)
        if hook:
            page.add_init_script(HOOK)
        if init:
            page.add_init_script(init)
        for pattern, handler in (routes or {}).items():
            page.route(pattern, handler)
        page.goto(f"http://127.0.0.1:{self.port}/interviews.html", wait_until="networkidle")
        return page, errors, outside


def run(page, text):
    page.fill("#mytext", text)
    page.click("#find")
    page.wait_for_function("!document.getElementById('find').disabled")


def stored(site):
    """The search index on disk, whichever way it is laid out: (index fields, [(year or None, rows, vectors)]) with the newest year first."""
    d = site.root / "data/search"
    if (d / "index.json").exists():
        index = json.loads((d / "index.json").read_text())
        parts = [(y["year"], json.loads((d / f"{y['year']}.json").read_text())["rows"], (d / f"{y['year']}.bin").read_bytes()) for y in index["years"]]
        return index, parts
    old = json.loads((d / "claims.json").read_text())
    blob, dim, years = (d / "claims.bin").read_bytes(), old["dim"], {}
    for n, row in enumerate(old["rows"]):
        years.setdefault(int((row[7] or "2016")[:4]), []).append(n)
    parts = [(y, [old["rows"][n] for n in years[y]], b"".join(blob[n * dim:(n + 1) * dim] for n in years[y])) for y in sorted(years, reverse=True)]
    return {k: v for k, v in old.items() if k != "rows"}, parts


def by_year(index, parts):
    """Serve the index split by year (the layout in pipeline/DATA.md), whatever is on disk."""
    files = {str(y): (rows, blob) for y, rows, blob in parts}
    listing = {"model": index.get("model", "Xenova/bge-small-en-v1.5"), "revision": "main", "pooling": "cls", "dim": index["dim"], "quant": "int8", "years": [{"year": y, "n": len(rows)} for y, rows, _ in parts]}

    def handler(route):
        stem, _, ext = route.request.url.split("/data/search/")[1].split("?")[0].partition(".")
        if stem == "index" and ext == "json":
            return route.fulfill(json=listing)
        if stem in files and ext == "json":
            return route.fulfill(json={"year": int(stem), "rows": files[stem][0]})
        if stem in files and ext == "bin":
            return route.fulfill(body=files[stem][1], content_type="application/octet-stream")
        return route.fulfill(status=404, body="")
    return {"**/data/search/**": handler}


def single_file(index, parts):
    """Serve the earlier layout, one claims.json and one claims.bin, which the page still reads."""
    rows = [r for _, part, _ in parts for r in part]
    old = {"model": index.get("model", "Xenova/bge-small-en-v1.5"), "pooling": "cls", "dim": index["dim"], "n": len(rows), "quant": "int8", "rows": rows}

    def handler(route):
        name = route.request.url.split("/data/search/")[1].split("?")[0]
        if name == "claims.json":
            return route.fulfill(json=old)
        if name == "claims.bin":
            return route.fulfill(body=b"".join(blob for _, _, blob in parts), content_type="application/octet-stream")
        return route.fulfill(status=404, body="")
    return {"**/data/search/**": handler}, rows


def check_right_claims_on_top(site, shot=""):
    index, parts = stored(site)
    routes, rows = single_file(index, parts)
    page, errors, outside = site.page(routes=routes)
    text = ("This sentence should come back with stored row 17 and nothing else on top. "
            "Mr. Smith said growth was 2.3% last year, which belongs with row 203 here. "
            "A third sentence sits near row 88 but is not quite the same vector as it. "
            "This sentence has no number in it and so matches nothing stored at all. "
            "Too short. Also short.")
    run(page, text)
    got = page.evaluate("""[...document.querySelectorAll('#mresults .mrow')].map(r => ({q: r.querySelector(':scope > q').textContent,
        hits: [...r.querySelectorAll('.mhit')].map(h => ({sim: parseFloat(h.querySelector('.sim').textContent), text: h.querySelector('q').textContent, link: h.querySelector('a') && h.querySelector('a').href}))}))""")
    assert [g["q"][:20] for g in got] == ["This sentence should", "Mr. Smith said growt", "A third sentence sit"], got
    for g, r in zip(got, (17, 203, 88)):
        assert g["hits"][0]["text"] == rows[r][1], (r, g["hits"][0], rows[r][1])
        assert g["hits"][0]["link"] == rows[r][5]
    assert got[0]["hits"][0]["sim"] == 1.0 and got[1]["hits"][0]["sim"] == 1.0
    assert 0.8 <= got[2]["hits"][0]["sim"] < 0.95, got[2]
    summary = page.inner_text("#msummary")
    assert "3 of 4 sentences have a stored fact-check at or above a similarity of 0.80" in summary, summary
    assert f"{len(rows):,} rated claims" in summary and "2 sentences under 6 words were left out" in summary, summary
    assert "This sentence has no number" in page.text_content("#mresults .unmatched")    # folded away, so not inner_text
    assert "2.3% last year" in got[1]["q"] and got[1]["q"].startswith("Mr. Smith"), "a decimal or an abbreviation split a sentence"
    if shot:
        page.locator("#check").screenshot(path=shot)
    # the slider filters what is already worked out; it does not run the embedder again
    calls = page.evaluate("window.__PL_TEST_CALLS")
    page.evaluate("const t = document.getElementById('thr'); t.value = 0.95; t.dispatchEvent(new Event('input', {bubbles: true}))")
    assert page.inner_text("#thrv") == "0.95"
    assert page.locator("#mresults .mrow").count() == 2 and "2 of 4 sentences" in page.inner_text("#msummary")
    page.evaluate("const t = document.getElementById('thr'); t.value = 0.6; t.dispatchEvent(new Event('input', {bubbles: true}))")
    assert page.locator("#mresults .mrow").count() == 3 and page.evaluate("window.__PL_TEST_CALLS") == calls
    assert not errors, errors
    assert not outside, outside
    page.context.close()


def check_split_by_year(site):
    """The layout in pipeline/DATA.md: the three newest years are compared first, the earlier ones only when asked for."""
    index, parts = stored(site)
    assert len(parts) > 3, "the preview index needs more than three years for this check"
    (newest, new_rows, _), (oldest, old_rows, _) = parts[0], parts[-1]
    page, errors, outside = site.page(routes=by_year(index, parts))
    fetched = []
    page.on("request", lambda r: fetched.append(r.url.split("/data/search/")[1]) if "/data/search/" in r.url else None)
    page.evaluate(f"window.__PL_TEST_BIN = 'data/search/{newest}.bin'")
    run(page, "This sentence should come back with row 2 of the newest year on top.")
    assert page.inner_text("#mresults .mrow .mhit q") == new_rows[2][1]
    summary = page.inner_text("#msummary")
    assert f"from {parts[2][0]} to {newest}" in summary and f"{sum(len(r) for _, r, _ in parts[:3]):,} rated claims" in summary, summary
    assert page.locator("#older").count() == 1 and str(parts[3][0]) in page.inner_text("#older") and str(oldest) in page.inner_text("#older")
    assert not any(f.startswith(str(oldest)) for f in fetched), "an early year was fetched before it was asked for"
    # a claim from the oldest year is only found once the earlier years are added, and adding them does not embed again
    page.evaluate(f"window.__PL_TEST_BIN = 'data/search/{oldest}.bin'")
    run(page, "An older claim, stored as row 1 of the oldest year, should need the extra years.")
    assert page.locator("#mresults .mrow").count() == 0, "an old claim matched before the old years were loaded"
    calls = page.evaluate("window.__PL_TEST_CALLS")
    page.click("#older")
    page.wait_for_function("!document.getElementById('find').disabled && !document.getElementById('older')")
    assert page.inner_text("#mresults .mrow .mhit q") == old_rows[1][1]
    assert page.evaluate("window.__PL_TEST_CALLS") == calls, "the extra years ran the embedder again"
    assert f"from {oldest} to {newest}" in page.inner_text("#msummary") and f"{sum(len(r) for _, r, _ in parts):,} rated claims" in page.inner_text("#msummary")
    assert not errors, errors
    assert not outside, outside
    page.context.close()


def check_failures(site):
    # nothing typed, and only short sentences
    page, errors, outside = site.page()
    page.click("#find")
    assert "Paste or type some text first" in page.inner_text("#mstate")
    run(page, "Too short. Still short.")
    assert "under 6 words" in page.inner_text("#mstate")
    page.context.close()

    # the index has not been built
    gone = lambda route: route.fulfill(status=404, body="")
    page, errors, outside = site.page(routes={"**/data/search/**": gone})
    run(page, "This sentence is long enough to be looked up in the index.")
    assert "The search index has not been built yet" in page.inner_text("#mstate"), page.inner_text("#mstate")
    assert not errors and not outside, (errors, outside)
    page.context.close()

    # the two index files disagree
    page, errors, outside = site.page(routes={"**/data/search/*.bin": lambda route: route.fulfill(body=b"\x01" * 1000, content_type="application/octet-stream")})
    run(page, "This sentence is long enough to be looked up in row 3 of the index.")
    assert "do not match each other" in page.inner_text("#mstate"), page.inner_text("#mstate")
    page.context.close()

    # the embedder hands back vectors of the wrong size
    page, errors, outside = site.page(init="window.__PL_TEST_EMBED = async s => s.map(() => new Float32Array(8));")
    run(page, "This sentence is long enough to be looked up in the index.")
    assert "different size from the stored index" in page.inner_text("#mstate")
    page.context.close()

    # no hook: the page asks before fetching anything, and "Not now" fetches nothing
    page, errors, outside = site.page(hook=False)
    run(page, "This sentence is long enough to be looked up in the index.")
    ask = page.inner_text("#mstate")
    assert "transformers.js library (4.3.2)" in ask and "jsDelivr" in ask and "Hugging Face" in ask and "not sent anywhere" in ask, ask
    assert not outside, outside
    page.click("#nodl")
    assert "Nothing was downloaded" in page.inner_text("#mstate") and not outside
    page.context.close()

    # no hook, download agreed to, jsDelivr unreachable: one request, to the pinned address, and a plain message
    page, errors, outside = site.page(hook=False, routes={"https://cdn.jsdelivr.net/**": lambda route: route.abort()})
    run(page, "This sentence is long enough to be looked up in the index.")
    page.click("#godl")
    page.wait_for_function("document.querySelector('#mstate .bad')")
    assert "could not be loaded from jsDelivr" in page.inner_text("#mstate"), page.inner_text("#mstate")
    assert outside == ["https://cdn.jsdelivr.net/npm/@huggingface/transformers@4.3.2/dist/transformers.min.js"], outside
    page.context.close()

    # WebAssembly switched off: said plainly, and nothing is fetched
    page, errors, outside = site.page(hook=False, init="Object.defineProperty(window, 'WebAssembly', {value: undefined}); try { localStorage.setItem('pl-matcher-ok', '4.3.2'); } catch (e) {}")
    run(page, "This sentence is long enough to be looked up in the index.")
    assert "WebAssembly is switched off or not supported" in page.inner_text("#mstate"), page.inner_text("#mstate")
    assert not outside, outside
    page.context.close()


def check_no_data(site_docs):
    """With no data at all the section still works and says what is missing. (docs/ holds data by now, so it is withheld here.)"""
    page, errors, outside = site_docs.page(routes={"**/data/**": lambda route: route.fulfill(status=404, body="")})
    run(page, "This sentence is long enough to be looked up in the index.")
    assert "The search index has not been built yet" in page.inner_text("#mstate")
    assert not errors and not outside, (errors, outside)
    page.context.close()


def test_matcher():
    site = Site(ROOT)
    try:
        check_right_claims_on_top(site)
        check_split_by_year(site)
        check_failures(site)
    finally:
        site.close()
    docs = Site("docs")
    try:
        check_no_data(docs)
    finally:
        docs.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--shot", default="", help="save a picture of the results here")
    a = ap.parse_args()
    site = Site(a.root)
    try:
        check_right_claims_on_top(site, a.shot)
        print("ok  the right claims come back on top; the slider filters without re-running")
        check_split_by_year(site)
        print("ok  index split by year: newest three first, earlier years on request")
        check_failures(site)
        print("ok  every failure is said plainly, and nothing leaves the site before the visitor agrees")
    finally:
        site.close()
    docs = Site("docs")
    try:
        check_no_data(docs)
        print("ok  with no data the section says the index is not built")
    finally:
        docs.close()
    sys.exit(0)

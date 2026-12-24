"""Open a page of the site in headless Chrome, report console errors and failed requests, and save a screenshot.

    python tests/shot.py --root tests/preview/site --page index.html --out /tmp/index.png [--width 1280] [--full]
        [--click "#play"] [--wait 1500] [--eval "document.title"] [--mobile]

Serves --root on a free local port for the length of the run. Exit status 1 if the page logged an error.
"""
import argparse
import contextlib
import functools
import http.server
import socket
import sys
import threading

from playwright.sync_api import sync_playwright


def serve(root):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a, **k):
            pass

    handler = functools.partial(Quiet, directory=root)
    with contextlib.closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="tests/preview/site")
    ap.add_argument("--page", default="index.html")
    ap.add_argument("--out", default="/tmp/shot.png")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=900)
    ap.add_argument("--full", action="store_true", help="capture the whole scrolling page")
    ap.add_argument("--mobile", action="store_true", help="390px wide phone viewport")
    ap.add_argument("--click", action="append", default=[], help="CSS selector to click before the shot (repeatable)")
    ap.add_argument("--wait", type=int, default=1200, help="milliseconds to wait after load and after each click")
    ap.add_argument("--eval", dest="js", default="", help="JavaScript expression to evaluate and print")
    ap.add_argument("--selector", default="", help="screenshot only this element")
    a = ap.parse_args()

    srv, port = serve(a.root)
    errors = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--disable-background-networking", "--disable-sync", "--no-first-run", "--disable-component-update"])
        ctx = b.new_context(viewport={"width": 390 if a.mobile else a.width, "height": 844 if a.mobile else a.height},
                            device_scale_factor=1, reduced_motion="reduce")
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("requestfailed", lambda r: errors.append(f"requestfailed: {r.url} {r.failure}"))
        page.on("response", lambda r: errors.append(f"http {r.status}: {r.url}") if r.status >= 400 and "/data/" not in r.url else None)
        page.goto(f"http://127.0.0.1:{port}/{a.page}", wait_until="networkidle")
        page.wait_for_timeout(a.wait)
        for sel in a.click:
            page.click(sel)
            page.wait_for_timeout(a.wait)
        if a.js:
            print("eval:", page.evaluate(a.js))
        if a.selector:
            page.locator(a.selector).first.screenshot(path=a.out)
        else:
            page.screenshot(path=a.out, full_page=a.full)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        if overflow > 2:
            errors.append(f"layout: page is {overflow}px wider than the window")
        b.close()
    srv.shutdown()
    print(f"saved {a.out}")
    for e in errors:
        print("ERROR", e)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()

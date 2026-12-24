"""Links are opened by code, and the numbers of a finding are looked for on the pages it cites.
Every name, figure and quotation here is invented."""
import socket
import types

import pytest
import requests
import tiny_pdf

import common
import evidence

FILL = "<p>" + "Invented filler sentence about nothing in particular. " * 40 + "</p>"


# ---------------------------------------------------------------- numbers: forgiving about form, strict about value

@pytest.mark.parametrize("why,page", [
    ("England gained 208,820 homes", "Table 1: 208 820 homes"), ("England gained 208 820 homes", "208,820"), ("England gained 208820 homes", "208\u2009820"),
    ("a rate of 4 per cent", "the rate was 4%"), ("a rate of 4%", "the rate was 4 percent"), ("the fall was 94.0%", "94%"),
    ("borrowing was £130,691 million", "£ million: 130,691 57,078"), ("borrowing (£ million) was 130,691", "it was £130,691 million"),
    ("1.5 million homes", "1,500,000 homes"), ("1,500,000 homes", "1.5 million homes"), ("13.581 million jobs", "Jobs, thousands: 13,581"),
    ("output fell by 0.3%", "growth −0.3%"), ("output changed by -0.3%", "output fell by 0.3%"), ("output fell by 0.2% and 0.3%", "Q3 -0.2 Q4 -0.3"),
    ("on 17 December 2026", "Published 2026-12-17"), ("on 17 December 2026", "week ending Dec 17, 2026"), ("on 17 December 2026", "17/12/2026"),
    ("on 8 July the figure was 67.3%", "As of July 8, 2021, 67.3% of people"), ("in 2024-25", "2024/25"), ("in 2024 to 2025", "2024-25"), ("in June 2019", "year ending June 2019"),
    ("two of three councils", "2 of 3 councils"), ("from 10 to 15 people", "10-15 people"), ("the third release", "nothing"), ("net zero", "nothing")])
def test_the_same_value_in_another_form_is_found(why, page):
    assert evidence.missing_number(why, [evidence.Numbers(page)]) == ""


@pytest.mark.parametrize("why,page,missing", [
    ("9,999 teachers were hired", "nothing here", "9,999"), ("England gained 208,821 homes", "208,820 homes", "208,821"),
    ("1.5 million homes", "a rise of 1.5%", "1.5 million"), ("output rose by 0.3%", "growth −0.3%", "0.3"), ("output changed by -0.3%", "growth was 0.3%", "0.3"),
    ("on 17 December 2026", "17 people in December 2026", "17 December 2026"), ("on 17 December 2026", "18 December 2026", "17 December 2026"),
    ("in June 2019", "year ending 2018", "June 2019"), ("a rate of 4%", "on 4 January", "4"), ("in the last two quarters", "Q3 and Q4", "two")])
def test_another_value_is_not_and_the_refusal_can_name_it(why, page, missing):
    assert evidence.missing_number(why, [evidence.Numbers(page)]) == missing


def test_figures_code_already_holds_count_with_their_sign_and_dates():
    known = evidence.Known([4.2, -0.3], ["2023-01-04", "2024-Q2", "2026-11"], [2019])
    assert evidence.missing_number("On 4 January 2023 it was 4.2%; it fell by 0.3% in 2024 and November 2026, as in 2019", [known]) == ""
    assert evidence.missing_number("It rose by 0.3%", [known]) == "0.3"


# ---------------------------------------------------------------- links

class Web:
    """Stands in for common.Http.look."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def look(self, url):
        self.asked.append(url)
        got = self.pages[url]
        if isinstance(got, Exception):
            raise got
        status, body, *rest = got
        final = rest[0] if rest else url
        return common.Look(status, final, "application/pdf" if body[:5] == b"%PDF-" else "text/html", body, False)


def html(text, title="Invented page"):
    return f"<html><head><title>{title}</title></head><body><main><p>{text}</p>{FILL}</main></body></html>".encode()


U = "https://statistics.invented.example/"


def test_a_page_is_opened_once_and_its_numbers_are_kept_but_not_its_text():
    web = Web({U + "a": (200, html("Invented homes built: 208,820."))})
    links = evidence.Links(web)
    first, second = links.open(U + "a#table-1"), links.open(U + "a")
    assert first is second and web.asked == [U + "a"] and first.state == evidence.READ
    assert evidence.missing_number("208 820 homes were built", [first.numbers]) == ""
    assert links.counts() == {"read": 1, "gone": 0, "unread": 0}


def test_a_pdf_counts_as_a_cited_page():
    got = evidence.Links(Web({U + "a.pdf": (200, tiny_pdf.make([["Invented release, table 3", "Total 57,078"]]))})).open(U + "a.pdf")
    assert got.state == evidence.READ and evidence.missing_number("57,078 were built", [got.numbers]) == ""


@pytest.mark.parametrize("answer,state,why", [
    ((404, b""), "gone", "the site answers 404 (page not found)"), ((410, b""), "gone", "410"),
    ((200, b"<html><head><title>Page not found - Invented Office</title></head><body><p>Sorry.</p></body></html>"), "gone", "the page says it was not found"),
    ((401, b""), "unread", "the site answered 401"), ((403, b""), "unread", "403"), ((429, b""), "unread", "429"), ((503, b""), "unread", "503"),
    (common.Blocked("no"), "unread", "robots.txt"), (requests.Timeout("slow"), "no answer", "it timed out")])
def test_a_dead_link_is_gone_and_a_shut_one_is_only_unread(answer, state, why):
    links = evidence.Links(Web({U: (200, html("Invented.")), U + "x": answer}))
    links.open(U)                                            # the network is there
    got = links.open(U + "x")
    assert got.state == state and why in got.why and got.numbers is None
    assert links.counts() == {"read": 1, "gone": int(state == "gone"), "unread": int(state != "gone")}


def unknown_host():
    e = requests.ConnectionError("Max retries exceeded")
    e.__cause__ = socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    return e


def test_a_site_that_does_not_exist_is_gone_only_when_the_network_is_up(monkeypatch):
    links = evidence.Links(Web({U: (200, html("Invented.")), "https://no.invented.example/": unknown_host()}))
    links.open(U)
    assert links.open("https://no.invented.example/").state == evidence.GONE
    # with no network every name is unknown: that says nothing about the link
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: (_ for _ in ()).throw(socket.gaierror(socket.EAI_NONAME, "x")))
    assert evidence.Links(Web({"https://no.invented.example/": unknown_host()})).open("https://no.invented.example/").state == evidence.NO_ANSWER


def test_three_silent_sites_and_no_answer_at_all_mean_there_is_no_network():
    pages = {f"https://site{n}.invented.example/": OSError("refused") for n in range(6)}
    web = Web(pages)
    links = evidence.Links(web)
    assert {links.open(u).state for u in pages} == {evidence.NO_ANSWER}
    assert len(web.asked) == 3 and links.online is False     # the rest are not asked: no point in waiting for each of them


def test_time_for_links_runs_out_and_the_rest_are_unread(monkeypatch):
    web = Web({U + str(n): (200, html("Invented.")) for n in range(3)})
    links = evidence.Links(web, minutes=0)
    now = [1000.0]
    monkeypatch.setattr(evidence.time, "time", lambda: now[0])
    assert links.open(U + "0").state == evidence.READ
    now[0] += 1
    assert "used up" in links.open(U + "1").why and web.asked == [U + "0"]


# ---------------------------------------------------------------- common.Http.look: one polite request

class Session:
    """A stand-in for requests.Session: each address gives (status, headers, body)."""

    def __init__(self, pages):
        self.pages, self.asked, self.headers = pages, [], {}

    def get(self, url, **kw):
        self.asked.append((url, kw.get("allow_redirects")))
        status, headers, body = self.pages.get(url, (404, {}, b""))
        return types.SimpleNamespace(status_code=status, headers=headers, url=url, text=body.decode("latin-1"), close=lambda: None,
                                     iter_content=lambda size: (body[i:i + size] for i in range(0, len(body), size)))


def client(pages, blocked=()):
    http = common.Http(min_delay=0)
    http.s = Session(pages)
    http.allowed = lambda url: not any(b in url for b in blocked)
    return http


def test_look_stops_at_the_limit_and_gives_a_pdf_more_room():
    http = client({U + "page": (200, {"Content-Type": "text/html"}, b"x" * 5000), U + "pdf": (200, {"Content-Type": "application/octet-stream"}, b"%PDF-" + b"x" * 5000)})
    page = http.look(U + "page", max_bytes=1000, max_pdf=9000)
    assert (page.status, len(page.body), page.cut) == (200, 1000, True)
    pdf = http.look(U + "pdf", max_bytes=1000, max_pdf=9000)
    assert len(pdf.body) == 5005 and not pdf.cut


def test_look_asks_robots_at_every_step_and_never_retries():
    http = client({U + "a": (302, {"Location": "/b"}, b""), U + "b": (301, {"Location": "https://shut.invented.example/c"}, b"")}, blocked=("shut.",))
    with pytest.raises(common.Blocked):
        http.look(U + "a")
    assert [u for u, follow in http.s.asked] == [U + "a", U + "b"] and not any(follow for _u, follow in http.s.asked)
    busy = client({U + "busy": (503, {}, b"")})
    assert busy.look(U + "busy").status == 503 and len(busy.s.asked) == 1
    loop = client({U + "loop": (302, {"Location": U + "loop"}, b"")})
    with pytest.raises(requests.TooManyRedirects):
        loop.look(U + "loop")
    nowhere = client({U + "n": (302, {"Location": "javascript:alert(1)"}, b"")})
    assert nowhere.look(U + "n") == common.Look(302, U + "n", "", b"", False)

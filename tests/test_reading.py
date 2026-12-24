"""The shared reader: a page, a PDF or fixed-width text becomes the document's own words, in order, and nothing else.
Every name, figure and quotation here is invented."""
import datetime as dt

import pytest
import tiny_pdf

import common
import reading

FILL = "Invented filler sentence about nothing in particular. "


def words(doc, kind=None):
    return [b.text for b in doc.blocks if kind in (None, b.kind)]


# ---------------------------------------------------------------- web pages

PAGE = f"""<html><head><title>Invented speech - Invented Office</title><meta property="article:published_time" content="2026-01-13T09:00:00Z"></head>
<body><header><a href="/">Invented Office</a></header><nav><ul><li>We will show this menu</li></ul></nav>
<div class="share-links">Share this page</div>
<main><h1>Invented speech</h1><p>Delivered on 13 January 2026. {FILL * 8}</p>
<h2>Roads</h2><p>We will build 40 miles of invented road<sup>3</sup> by 2028. [Applause] Thank you.</p>
<p><strong>Schools and colleges</strong></p>
<ul><li>open 12 invented schools</li><li>hire 300 invented teachers[4]</li></ul>
<p>We will plant trees in every invented<br>county.</p><p hidden>We will never be seen.</p></main>
<footer>We will show this footer</footer><script>var we = "will not be read";</script></body></html>"""


def test_a_page_is_its_own_words_without_menus_marks_or_stage_directions():
    doc = reading.from_html(PAGE)
    text = doc.text
    for gone in ("menu", "Share this", "footer", "never be seen", "will not be read", "[Applause]", "[4]", "road3"):
        assert gone not in text, gone
    assert "We will build 40 miles of invented road by 2028. Thank you." in words(doc, "p")
    assert "We will plant trees in every invented county." in words(doc, "p")            # <br> before a small letter only breaks the line
    assert words(doc, "li") == ["open 12 invented schools", "hire 300 invented teachers"]
    # the heading each block stands under, a line all in bold included; the page's own title is not one
    assert {b.text: b.where for b in doc.blocks}["We will build 40 miles of invented road by 2028. Thank you."] == "Roads"
    assert {b.text: b.where for b in doc.blocks}["open 12 invented schools"] == "Schools and colleges"
    assert any(h.startswith("2026-01-13") for h in doc.hints) and doc.kind == "html"


def test_a_line_break_that_may_end_a_sentence_leaves_a_doubt_on_both_sides():
    doc = reading.from_html(f"<main><p>{FILL * 10}</p><p>We will build homes in Invented Town<br>Schools will open in 2028.</p></main>")
    broken = [b.text for b in doc.blocks if reading.DOUBT in b.text]
    assert broken and all("Invented Town" in t or "Schools" in t for t in broken)
    assert doc.quote_problem("We will build homes in Invented Town") == ""               # the mark is ignored by every comparison


def test_a_page_that_is_mostly_a_side_part_is_not_thrown_away():
    doc = reading.from_html(f'<body><div class="menu-page"><p>We will build 5 invented bridges. {FILL * 20}</p></div><nav>Home</nav></body>')
    assert "We will build 5 invented bridges." in doc.text and "Home" not in doc.text


def test_a_quote_may_also_be_checked_against_the_page_as_it_is_shown():
    doc = reading.from_html(f"<main><p>We will open 9 invented clinics<sup>2</sup> by 2027. {FILL * 10}</p></main>")
    assert doc.quote_problem("We will open 9 invented clinics by 2027.") == ""           # without the footnote mark, as a reader hears it
    assert doc.quote_problem("We will open 19 invented clinics by 2027.") == "the quote is not in the document"


# ---------------------------------------------------------------- PDFs

def test_pdf_lines_become_paragraphs_and_the_furniture_goes():
    long = "We will invest in long-term invented projects and in every invented county across the whole of the state."
    pages = [[f"Invented State of the State {2026}", "WATER", long, "We will replace 1,000 miles of invented pipe within ten years and we will build",
              "invented reser-", "voirs for the reservoirs programme in every part of the state that needs one now.", "1"],
             ["Invented State of the State 2026", "This is a matter for long-", "term thinking, and we have invented plans that run across the whole of the coming decade.",
              "We will hire 300 invented engineers by the end of the year so that the work can begin at last.1", "1 Invented footnote: we will not be quoted.", "2"],
             ["Invented State of the State 2026", long.replace("We will invest", "We will also invest"), "3"]]
    doc = reading.from_pages(reading.pdf_pages(tiny_pdf.make(pages)))
    assert "Invented State of the State" not in doc.text and "footnote" not in doc.text              # running header, footnote
    assert not any(t.strip() in ("1", "2", "3") for t in words(doc)) and doc.kind == "pdf"            # page numbers
    assert "build invented reservoirs for the reservoirs programme" in doc.text                       # the document writes it whole elsewhere
    assert "long-term thinking" in doc.text                                                           # and this one with its hyphen
    hired = next(b for b in doc.blocks if "300 invented engineers" in b.text)
    page = [p for o, p in hired.pages if o <= hired.text.index("We will hire")][-1]
    assert page == 2 and "at last." in hired.text and "at last.1" not in hired.text
    assert doc.quote_problem("We will hire 300 invented engineers by the end of the year so that the work can begin at last.") == ""


def test_a_word_broken_at_the_line_end_that_the_document_never_writes_elsewhere_is_a_doubt():
    line = "We will bring in the new invented scheme for all of our farmers and for the agro-"
    doc = reading.from_pages(["\n".join([line, "forestry sector, which has waited long enough for its share of the money.", FILL * 3])])
    hit = next(b.text for b in doc.blocks if "agro" in b.text)
    assert reading.DOUBT in hit                                                                       # "agroforestry" or "agro-forestry"?


def test_a_figure_at_the_top_of_a_page_is_not_taken_for_its_number():
    a = "We will build every one of the new invented homes that this state needs and we will finish them all by"
    doc = reading.from_pages([a, "2028\nand not a day later than that, because the people of this invented state have waited long enough.", FILL])
    assert "finish them all by 2028 and not a day later" in doc.text


def test_fixed_width_text_is_joined():
    doc = reading.from_text("Invented remarks\n\n    We will repeal the invented levy in our first year, and we will cut the\ninvented fee "
                            "for every household that pays it now.\n\n    We will not raise the invented tax on working people in any year of\nthis invented Parliament.\n")
    assert "We will repeal the invented levy in our first year, and we will cut the invented fee for every household that pays it now." in words(doc, "p")
    assert "We will not raise the invented tax on working people in any year of this invented Parliament." in words(doc, "p")


# ---------------------------------------------------------------- sentences and dates

def test_sentences_do_not_end_at_titles_initials_or_numbers():
    text = ("Mr. J. Smith of the U.S. Senate spoke. I will sign H.B. 12 at No. 10 today. We will spend $1.5 million by Dec. 31. "
            "We live in the U.S. We will stay. “We will act now.” Then we left")
    got = [text[a:b] for a, b in reading.sentences(text)]
    assert got == ["Mr. J. Smith of the U.S. Senate spoke.", "I will sign H.B. 12 at No. 10 today.", "We will spend $1.5 million by Dec. 31.",
                   "We live in the U.S.", "We will stay.", "“We will act now.”", "Then we left"]


@pytest.mark.parametrize("text,want", [
    ("on 13 January 2026 we", {(2026, 1, 13)}), ("January 13th, 2026", {(2026, 1, 13)}), ("2026-01-13T09:00", {(2026, 1, 13)}), ("01/13/2026", {(2026, 1, 13)}),
    ("4/7/2021", {(2021, 7, 4), (2021, 4, 7)}), ("17 and 18 December 2026", {(2026, 12, 17), (2026, 12, 18)}), ("in September 2026", {(2026, 9, 0)}),
    ("we may 5 times march 3 miles", set()), ("version 1.2.2026.4", set()), ("31 February 2026", {(2026, 2, 0)}), ("on 4 July", {(0, 7, 4)})])
def test_dates_in_the_forms_documents_use(text, want):
    got = {(f.year, f.month, f.day) for f in reading.find_dates(text)}
    assert got == want


# ---------------------------------------------------------------- fetching a listed document

class Site:
    """Answers with what it is given; counts what it is asked."""

    def __init__(self, body=b"", kind="text/html", status=200, url=None, fail=None, allow=True):
        self.body, self.kind, self.status, self.url, self.fail, self.allow, self.asked = body, kind, status, url, fail, allow, []

    def allowed(self, url):
        return self.allow

    def get(self, url, **_kw):
        self.asked.append(url)
        if self.fail:
            raise self.fail
        return type("R", (), {"content": self.body, "headers": {"Content-Type": self.kind}, "status_code": self.status, "url": self.url or url})()


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "ROOT", tmp_path)
    monkeypatch.setattr(common, "today", lambda: "2026-12-24")
    return tmp_path


URL = "https://documents.invented.example/speech"


def test_a_document_is_asked_for_once_a_week_and_kept_only_in_the_cache(place, monkeypatch):
    site = Site(PAGE.encode())
    got = reading.Reader(site).read({"url": URL})
    assert got.doc and (got.status, got.source, got.why) == (200, "fetched", "") and site.asked == [URL]
    kept = [p.relative_to(place).as_posix() for p in place.rglob("*") if p.is_file()]
    assert len(kept) == 2 and all(k.startswith("pipeline/cache/documents/") for k in kept)
    again = reading.Reader(site).read({"url": URL})
    assert again.source == "cache" and again.doc.text == got.doc.text and site.asked == [URL]
    monkeypatch.setattr(common, "today", lambda: (dt.date(2026, 12, 24) + dt.timedelta(days=reading.FRESH_DAYS + 1)).isoformat())
    assert reading.Reader(site).read({"url": URL}).source == "fetched" and len(site.asked) == 2


def test_a_pdf_comes_back_from_the_cache_with_its_pages(place):
    line = "We will build one invented bridge a year for the whole of the coming decade in every part of the state."
    site = Site(tiny_pdf.make([[line] * 6, ["We will hire 90 invented welders by 2027, and we will train them here in the state."]]), "application/pdf")
    first, second = (reading.Reader(site).read({"url": URL}) for _ in range(2))
    assert (first.source, second.source) == ("fetched", "cache") and first.doc.blocks == second.doc.blocks
    assert any(p == 2 for b in second.doc.blocks for _o, p in b.pages)


def test_a_dry_run_keeps_nothing(place):
    assert reading.Reader(Site(PAGE.encode()), keep=False).read({"url": URL}).doc
    assert list(place.rglob("*")) == []


@pytest.mark.parametrize("site,why,status", [
    (Site(fail=common.Blocked("no")), "robots.txt does not allow it", 0),
    (Site(fail=RuntimeError("404 for https://documents.invented.example/speech")), "the site answered 404", 404),
    (Site(fail=OSError("no network")), "it could not be fetched (OSError)", 0),
    (Site(b"<html><body>Please turn on JavaScript</body></html>"), "no readable text was found in it", 200),
    (Site(b"%PDF-1.7 broken", "application/pdf"), "the PDF could not be read", 200),
    (Site(b"PK\x03\x04 a zip", "application/zip"), "it is not a web page or a PDF", 200),
    (Site(PAGE.encode(), url="https://elsewhere.invented.example/", allow=False), "leads on to a page that may not be fetched", 200)])
def test_what_cannot_be_read_says_why(place, site, why, status):
    got = reading.Reader(site).read({"url": URL})
    assert got.doc is None and why in got.why and got.status == status
    assert not list(place.rglob("*.txt"))


def test_a_closed_reader_uses_only_what_is_already_here(place):
    site = Site(PAGE.encode())
    reading.Reader(site).read({"url": URL})
    reader = reading.Reader(site)
    reader.closed = "no time left"
    assert reader.read({"url": URL}).source == "cache" and reader.read({"url": URL + "/2"}).why == "no time left" and site.asked == [URL]


def test_addresses_are_asked_for_over_https_and_a_drive_link_as_the_file():
    assert reading.address("http://governor.invented.example/a.pdf") == "https://governor.invented.example/a.pdf"
    assert reading.address("https://drive.google.com/file/d/1AbC_d-9/view?usp=sharing") == "https://drive.google.com/uc?export=download&id=1AbC_d-9"


def test_bytes_are_read_as_utf8_whatever_the_header_says_and_else_as_sent():
    page = f"<main><p>We will cut the invented fee to £9 — for good. {FILL * 10}</p></main>"
    for body, sent in ((page.encode(), "text/html; charset=iso-8859-1"), (page.encode("cp1252"), "text/html; charset=windows-1252")):
        assert "£9 — for good" in reading.page(body, sent).text
    assert reading.page(b"\x89PNG....", "image/png") is None

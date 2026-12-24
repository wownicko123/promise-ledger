"""The shared reader: a page, a PDF or fixed-width text becomes the document's own words, in order, and nothing else.
Every name, figure and quotation here is invented."""
import datetime as dt
import json
from pathlib import Path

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


def test_an_article_is_kept_whatever_its_class_names_and_however_long_the_menus():
    """WordPress names an article after its tags, page builders call every block a widget, and a state's menus can hold more words than a speech."""
    menu = "".join(f'<li class="menu-item"><a>Invented agency number {n} and all of its many invented services</a></li>' for n in range(200))
    doc = reading.from_html(f"""<html><head><title>Invented address – Office of the Governor</title></head><body class="single has-sidebar menu-open"><div id="page" class="site-with-sidebar">
<header class="site-header"><div class="topnav"><ul>{menu}</ul></div></header><div class="mobile-menu"><ul>{menu}</ul></div>
<article class="post type-post tag-budget category-news"><h1>Invented address</h1><div class="elementor-widget elementor-widget-text-editor"><p>We will build 5 invented bridges. {FILL * 4}</p></div>
<div class="elementor-widget"><p>We will open 6 invented parks. {FILL * 4}</p></div><div class="share-this"><p>We will share this.</p></div><div class="post-tags"><p>Tagged: budget.</p></div></article>
<aside><p>We will list more here.</p></aside></div><footer class="site-footer"><ul>{menu}</ul></footer></body></html>""")
    assert "We will build 5 invented bridges." in doc.text and "We will open 6 invented parks." in doc.text
    assert not any(gone in doc.text for gone in ("agency number", "share this", "Tagged", "list more"))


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


def test_a_pdf_as_a_browser_prints_it_gives_every_commitment_word_for_word():
    """Two columns, justified, words broken at line ends, a running header and page numbers: the text of the fixture is invented."""
    import documents
    folder = Path(__file__).parent / "fixtures" / "documents"
    doc = reading.from_pages(reading.pdf_pages((folder / "invented_address.pdf").read_bytes()))
    said = {reading.quote_norm(line) for line in (folder / "invented_address.txt").read_text(encoding="utf-8").splitlines()}
    who, problem = documents.maker({"title": "x", "country": "US", "level": "state", "area": "TX", "office": "Governor of Texas", "made_by": "Pat Example", "date": "2026-01-13"}, {})
    hits, _n = documents.commitments(doc, who, documents.Voice(who, {}))
    commitments = {t for t in said if not t.startswith("i am proposing")}                       # a mere proposal is not offered
    assert problem == "" and {reading.quote_norm(h["quote"]) for h in hits} == commitments and len(said) == 39 and 20 < len(commitments) < 39
    assert [b.text for b in doc.blocks if b.kind == "h"][:2] == ["Chapter 1: Invented homes", "Chapter 2: Invented schools"]
    assert "State of the State address" not in doc.text and reading.DOUBT not in doc.text and documents.date_check(doc, "2026-01-13")[0] == "page"


def test_the_sign_at_a_line_end_says_whether_the_word_was_broken():
    tail = ["of the state and in the towns along the invented river that need it most of all.", FILL * 2]
    # a document that marks broken words with a hyphen of its own and writes real ones as "-" leaves nothing to guess
    doc = reading.from_pages(["\n".join(["We will invest in long-term invented projects, in the invented infra‐", "structure of the state, and in the long-", "awaited invented railway " + tail[0], *tail[1:]])])
    assert "the invented infrastructure of the state, and in the long-awaited invented railway" in doc.text and reading.DOUBT not in doc.text
    # a soft hyphen always marks a broken word
    doc = reading.from_pages(["\n".join(["We will invest in the invented agrofor\u00ad", "estry projects " + tail[0], *tail[1:]])])
    assert "invented agroforestry projects" in doc.text and "\u00ad" not in doc.text and reading.DOUBT not in doc.text


def test_a_heading_after_a_full_line_is_still_a_heading():
    full = "We have worked hard for every invented family in this state, and you can see it in every county now."
    doc = reading.from_pages(["\n".join([full, full, "Chapter 2: Invented schools", "We will hire 300 invented teachers by 2027, and we will train every one of them here in this state.", full])])
    assert "Chapter 2: Invented schools" in words(doc, "h") and reading.DOUBT not in doc.text


def test_a_sentence_repeated_with_another_figure_is_not_a_running_header():
    rest = [FILL.strip()] * 10
    pages = [[f"Chapter {1 + n // 2}, page {n + 3}", f"We will cut the invented fee by {f}% this year.", *rest] for n, f in enumerate((10, 3, 29, 12))]
    doc = reading.from_pages(["\n".join(p) for p in pages])
    assert "Chapter" not in doc.text and all(f"by {f}% this year." in doc.text for f in (10, 3, 29, 12))


def test_a_letter_the_file_does_not_explain_never_becomes_a_space():
    """Some PDFs give a joined "fi" as a control character. "Within five years" must not be read as "within ve years"."""
    import documents
    doc = reading.from_pages(["We will repeal the invented levy within \x1cve years.\nWe will hire 300 invented teachers by 2027.\n" + FILL * 2])
    assert "within ve years" not in doc.text and "within \ufffdve years" in doc.text
    who, _ = documents.maker({"title": "x", "country": "US", "level": "state", "area": "TX", "office": "Governor of Texas", "made_by": "Pat Example", "date": "2026-01-13"}, {})
    hits, _n = documents.commitments(doc, who, documents.Voice(who, {}))
    assert [h["quote"] for h in hits] == ["We will hire 300 invented teachers by 2027."]


def test_a_space_the_file_does_not_explain_is_still_a_space():
    """One font of Labour's 2024 manifesto keeps its space under number 7. Half of its commitments were not seen because of that."""
    import documents
    said = ["We will introduce legislation to remove the right of invented peers to sit in the invented house and in the committees of the state.",
            "It is a matter for all of us and for the people we serve, and it will be done with care by our invented ministers.",
            "We will hire 300 invented teachers by 2027 and we will train them in the towns of the invented valley.",
            "The invented bene\x1cts of\x07the\x07plan will be felt in\x07the o\x1cces and the \x1celds of our invented state."]
    lines = [t if n == 3 else t.replace(" ", "\x07") for n, t in enumerate(said)]
    pages = [[*(x for t in lines for x in (t, "")), *[FILL.strip()] * 4]]
    doc = reading.from_pages(reading.pdf_pages(tiny_pdf.make(pages)))
    assert all(doc.quote_problem(t) == "" for t in said[:3]) and "\x07" not in doc.raw
    assert "bene\ufffdts of the plan" in doc.text and "o\ufffdces and the \ufffdelds" in doc.text       # a joined "fi" in the same file stays a letter gone wrong
    who, _ = documents.maker({"title": "x", "country": "US", "level": "state", "area": "TX", "office": "Governor of Texas", "made_by": "Pat Example", "date": "2026-01-13"}, {})
    assert {h["quote"] for h in documents.commitments(doc, who, documents.Voice(who, {}))[0]} == {said[0], said[2]}


@pytest.mark.parametrize("text, spaces", [
    ("remove#the#right#of#peers. It#is#a#matter#for#all#of#us, and#it#will#be#done#with#care", {"#"}),
    ("the bene#ts of the o#ce, in#ation and pro#ts for a#ordable #elds, " * 20, set()),                          # a joined "fi" or "fl"
    ("the na#onal educa#on ac#on plan, and an elec#on on it, " * 20, set()),                                     # ... or "ti"
    ("we don#t think that it#s right, and we#re sure they#ll say that isn#t so, " * 20, set()),                  # an apostrophe
    ("a state#of#the#art and year#on#year plan, one#to#one and long#term, well#being and low#income, " * 20, set()),        # a hyphen
    ("of#the plan", set()),                                                                                      # too little to go by
], ids=["space", "fi", "ti", "apostrophe", "hyphen", "too-little"])
def test_what_counts_as_a_files_own_space(text, spaces):
    for sign in "\x07\x1c\ufffd":
        assert reading.own_spaces(text.replace("#", sign)) == {sign for _ in spaces}


def test_only_the_first_pages_are_read_where_the_list_says_so():
    book = tiny_pdf.make([["We will hire 300 invented teachers by 2027."], ["We will build 9 invented clinics by 2028."], ["We will plant trees."]])
    assert len(reading.pdf_pages(book)) == 3 and [("teachers" in t, "clinics" in t) for t in reading.pdf_pages(book, first=2)] == [(True, False), (False, True)]


def test_signs_that_stand_alone_begin_a_list_item():
    doc = reading.from_pages(["We will:\n\ufffd cut the invented fee by 5% this year,\n\ufffd hire 300 invented teachers by 2027,\n\uf138 build 9 invented clinics.\n" + FILL * 2])
    assert [b.text for b in doc.blocks if b.kind == "li"] == ["cut the invented fee by 5% this year,", "hire 300 invented teachers by 2027,", "build 9 invented clinics."]


def test_a_footnote_mark_that_stands_apart_is_a_doubt():
    doc = reading.from_pages([f"We will cut the invented fee by 5% this session 1 , and we will do it here. 2 We will hire 300 invented teachers. We will act under Section 12, too. {FILL}"])
    assert "session 1 ," not in doc.text and "here. 2 We" not in doc.text and doc.text.count(reading.DOUBT) == 2 and "Section 12, too" in doc.text


def test_a_refrain_is_not_a_running_header():
    pages = []
    for n in range(6):
        lines = [FILL.strip()] * 12
        lines.insert([0, 2, 11, 1, 10, 3][n], "And we are not done yet, my friends.")
        pages.append("\n".join(["Invented address 2026", *lines, "votes from both invented parties."]))
    text = reading.from_pages(pages).text
    assert text.count("we are not done yet") == 6 and text.count("votes from both invented parties.") == 6 and "Invented address 2026" not in text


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


def test_a_stored_pdf_from_before_a_change_to_the_reader_is_read_again(place):
    site = Site(tiny_pdf.make([[FILL.strip()] * 8]), "application/pdf")
    assert [reading.Reader(site).read({"url": URL}).source for _ in range(2)] == ["fetched", "cache"]
    assert reading.Reader(site).read({"url": URL, "pages": 1}).source == "fetched"                  # another number of pages is another text
    site.asked.clear()
    assert reading.Reader(site).read({"url": URL}).source == "fetched"
    about = next(place.rglob("*.json"))
    kept = json.loads(about.read_text(encoding="utf-8"))
    about.write_text(json.dumps({**kept, "pdf_text": kept["pdf_text"] - 1}), encoding="utf-8")
    assert reading.Reader(site).read({"url": URL}).source == "fetched" and len(site.asked) == 2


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


@pytest.mark.parametrize("quote, found", [
    ("Labour will create a new Border Security Command", True),                  # some PDFs give "Securit y"
    ("full fibre and gigabit-capable broadband to every home", True),            # ... and "gigabit- capable"
    ("we will create a new Border Security Command", False),                     # other words
    ("a new Border Security Command with 100 officers", False),
    ("Labour will create a new Border … broadband to every home and business", True),
    ("broadband to every home and … Labour will create a new Border", False),    # the wrong way round
])
def test_a_space_inside_a_word_of_a_pdf_does_not_hide_a_quote(quote, found):
    text = "Labour will create a new Border Securit y Command, with hundreds of officers. We will bring full fibre and gigabit- capable broadband to every home and business."
    assert (reading.quote_problem(quote, text) == "") is found
    assert (reading.quote_problem(quote, reading.Normed(reading.quote_norm(text))) == "") is found

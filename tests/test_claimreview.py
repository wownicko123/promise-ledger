"""Tests for pipeline/claimreview.py: one ClaimReview object or one API claim in, ledger claim records out.

Every publisher in the fixtures is invented and sits on a reserved example domain. Real site names
appear only in the tests of config/checkers.yml, where the point is that the real list matches them.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

import claimreview as cr  # noqa: E402
import common  # noqa: E402
import schema  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "claimreview"

# What a stored claim may contain: exactly what schema.claim() builds, plus the licence of the metadata.
STORED = {"id", "text", "speaker", "person_id", "said_on", "context", "rating", "rating_label", "checker",
          "checker_site", "url", "title", "reviewed_on", "country", "area", "topics", "via", "first_seen",
          "last_seen", "retrieved"}


@pytest.fixture(scope="module")
def checkers():
    return cr.load_checkers(FIX / "checkers.yml")


@pytest.fixture(scope="module")
def real():
    return cr.load_checkers()


def review(**changes) -> dict:
    """A complete, ordinary ClaimReview from an invented publisher. Pass key=value to change a field, key=DROP to remove it."""
    base = {
        "@context": "http://schema.org", "@type": "ClaimReview",
        "author": {"@type": "Organization", "name": "Typed By Publisher", "url": "https://example.org/"},
        "claimReviewed": "The town built 300 homes last year.",
        "datePublished": "2022-03-02",
        "headline": "Did the town build 300 homes?",
        "itemReviewed": {"@type": "Claim", "author": {"@type": "Person", "name": "Alex Sample"}, "datePublished": "2022-02-27"},
        "reviewRating": {"@type": "Rating", "alternateName": "Mostly False", "ratingValue": 2, "bestRating": 5, "worstRating": 1},
        "sdLicense": "https://creativecommons.org/licenses/by/4.0/",
        "url": "https://example.org/checks/homes",
    }
    for k, v in changes.items():
        if v is DROP:
            base.pop(k, None)
        else:
            base[k] = v
    return base


DROP = object()


def one(checkers, **changes) -> dict:
    """The single record an ordinary review gives after the changes."""
    out = cr.from_feed_review(review(**changes), checkers)
    assert len(out) == 1, out
    return out[0]


# ---------------------------------------------------------------- config/checkers.yml (the real list)

def test_real_list_names_the_expected_fact_checkers(real):
    # PolitiFact and Full Fact are deliberately absent: their terms do not allow their records to be stored without permission
    assert [c.name for c in real.entries] == [
        "FactCheck.org", "The Washington Post Fact Checker", "Snopes", "AP Fact Check",
        "Reuters Fact Check", "USA Today", "Lead Stories", "Check Your Fact", "CNN",
        "Channel 4 FactCheck", "BBC", "The Ferret Fact Service", "FactCheckNI"]
    assert {c.name: c.country for c in real.entries if c.country == "UK"} == {
        "Channel 4 FactCheck": "UK", "BBC": "UK", "The Ferret Fact Service": "UK", "FactCheckNI": "UK"}
    assert all(c.country in ("US", "UK") and c.sites and c.note for c in real.entries)
    assert len(real.sites()) == len(set(real.sites())) == 14


@pytest.mark.parametrize("url, name, country", [
    ("https://www.factcheck.org/2024/05/a-check/", "FactCheck.org", "US"),
    ("https://factcheck.org/2026/12/a-check/", "FactCheck.org", "US"),
    ("HTTPS://WWW.FACTCHECK.ORG/2024/05/a-check/", "FactCheck.org", "US"),
    ("https://www.washingtonpost.com/politics/2024/05/01/a-check/", "The Washington Post Fact Checker", "US"),
    ("https://www.snopes.com/fact-check/a-check/", "Snopes", "US"),
    ("https://apnews.com/article/fact-check-a-check-0123456789", "AP Fact Check", "US"),
    ("https://www.reuters.com/fact-check/a-check-2024-05-01/", "Reuters Fact Check", "US"),
    ("https://www.usatoday.com/story/news/factcheck/2024/05/01/a-check/1234/", "USA Today", "US"),
    ("https://leadstories.com/hoax-alert/2024/05/a-check.html", "Lead Stories", "US"),
    ("https://checkyourfact.com/2024/05/01/a-check/", "Check Your Fact", "US"),
    ("https://edition.cnn.com/2024/05/01/politics/fact-check-a-check/index.html", "CNN", "US"),
    ("https://www.channel4.com/news/factcheck/a-check", "Channel 4 FactCheck", "UK"),
    ("https://www.bbc.co.uk/news/12345678", "BBC", "UK"),
    ("https://www.bbc.com/news/articles/abc123", "BBC", "UK"),
    ("https://www.theferret.scot/a-check/", "The Ferret Fact Service", "UK"),
    ("https://factcheckni.org/articles/a-check/", "FactCheckNI", "UK"),
])
def test_real_list_matches_each_site_with_or_without_www_in_any_case(real, url, name, country):
    checker, site = real.match(url)
    assert checker.name == name
    assert site in checker.sites
    assert real.country(checker, url) == country


@pytest.mark.parametrize("url", [
    "https://notfactcheck.org/2024/05/x/",                  # a different site that ends the same way
    "https://factcheck.org.elsewhere.example/x/",           # a listed name used as a subdomain of another site
    "https://www.politifact.com/factchecks/2020/jan/01/someone/a-claim/",   # not listed until PolitiFact gives permission
    "https://fullfact.org/economy/a-check/",                # not listed until Full Fact gives permission
    "https://factcheck.afp.com/a-check",                    # a real fact-checker that is not on the list
    "https://example.org/checks/1",
    "https://co.uk/x", "https://uk/x", "https:///nohost", "not a url", "", None,
])
def test_a_site_that_is_not_listed_never_matches(real, url):
    assert real.match(url) is None


@pytest.mark.parametrize("url, country", [
    ("https://www.reuters.com/world/uk/fact-check-a-claim-2024-05-01/", "UK"),
    ("https://www.reuters.com/world/UK/fact-check-a-claim/", "UK"),
    ("https://www.reuters.com/fact-check/a-claim-2024-05-01/", "US"),
    # older Reuters addresses began "uk-factcheck-" for stories about the US too: not a UK section
    ("https://www.reuters.com/article/uk-factcheck-a-claim-idUSKBN000000", "US"),
    ("https://apnews.com/article/fact-check-a-claim-0123", "US"),
    ("https://apnews.com/united-kingdom/fact-check-a-claim", "UK"),
])
def test_reuters_and_ap_are_us_unless_the_address_is_in_a_uk_section(real, url, country):
    checker, _ = real.match(url)
    assert real.country(checker, url) == country


@pytest.mark.parametrize("entry, message", [
    ({"name": "X", "sites": ["co.uk"], "country": "UK"}, "not a site's own domain"),
    ({"name": "X", "sites": ["https://example.org/"], "country": "UK"}, "not a site's own domain"),
    ({"name": "X", "sites": [], "country": "UK"}, "at least one site"),
    ({"name": "X", "sites": ["example.org"], "country": "FR"}, "country must be"),
    ({"sites": ["example.org"], "country": "US"}, "needs a name"),
])
def test_a_mistake_in_the_list_stops_the_run(tmp_path, entry, message):
    f = tmp_path / "checkers.yml"
    f.write_text(yaml.safe_dump({"checkers": [entry]}), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        cr.load_checkers(f)


def test_a_site_listed_for_two_fact_checkers_stops_the_run(tmp_path):
    f = tmp_path / "checkers.yml"
    f.write_text(yaml.safe_dump({"checkers": [{"name": "A", "sites": ["example.org"], "country": "US"},
                                              {"name": "B", "sites": ["www.Example.org"], "country": "UK"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="already listed for A"):
        cr.load_checkers(f)


# ---------------------------------------------------------------- config/labels.yml (the real map)

MAPPED = [
    # PolitiFact
    ("True", "true"), ("Mostly True", "mostly-true"), ("Half True", "mixed"), ("Mostly False", "mostly-false"),
    ("False", "false"), ("Pants on Fire", "false"), ("Pants on Fire!", "false"),
    # The Ferret
    ("FFS!", "false"), ("FFS", "false"),
    # The Washington Post Fact Checker, as its own guide describes the scale
    ("Geppetto Checkmark", "true"), ("One Pinocchio", "mostly-true"), ("Two Pinocchios", "mixed"),
    ("Three Pinocchios", "mostly-false"), ("Four Pinocchios", "false"),
    # FactCheckNI, as its ratings page and as its cards print them
    ("Accurate", "true"), ("Accurate with considerations", "mostly-true"), ("ACCURATE WITH CONSIDERATION", "mostly-true"),
    ("Mixture", "mixed"), ("Inaccurate with considerations", "mostly-false"), ("INACCURATE WITH CONSIDERATION", "mostly-false"),
    ("Inaccurate", "false"),
    # plain wording already in the file
    ("Correct", "true"), ("Mostly Correct", "mostly-true"), ("Mostly Accurate", "mostly-true"), ("Mixed", "mixed"),
    ("Half Right", "mixed"), ("Mostly Incorrect", "mostly-false"), ("Mostly Inaccurate", "mostly-false"), ("Incorrect", "false"),
    ("Wrong", "false"), ("Falso", "false"), ("Partly False", "mixed"), ("Partly accurate", "mixed"),
    # findings that are not a point between true and false
    ("Misleading", "misleading"), ("Distorts the Facts", "misleading"), ("Not the Whole Story", "misleading"), ("Spins the facts", "misleading"),
    ("Exaggerates", "misleading"), ("Exaggerated", "misleading"), ("Cherry Picks", "misleading"), ("Cherry-picked number", "misleading"),
    ("Lacks context", "misleading"), ("Needs context", "misleading"), ("Missing context", "misleading"), ("Out of Context", "misleading"),
    ("No Evidence", "unsupported"), ("No evidence.", "unsupported"), ("Unsupported", "unsupported"), ("Unproven", "unsupported"),
    ("Unsubstantiated", "unsupported"), ("Baseless", "unsupported"), ("Disputed", "unsupported"), ("In dispute", "unsupported"),
    ("Doubtful", "unsupported"), ("Not plausible", "unsupported"), ("Experts Disagree", "unsupported"),
    # the BBC's sentences that would read the same about any claim
    ("This is correct.", "true"), ("This is accurate", "true"), ("This is false.", "false"), ("That’s not right.", "false"),
    ("This needs context.", "misleading"), ("There is no evidence to support this claim.", "unsupported"),
    # case and punctuation do not count
    ("FALSE", "false"), ("false.", "false"), ("mostly-true", "mostly-true"), ("Half-True", "mixed"),
    # the label, a full stop, and then the explanation: FactCheckNI and the BBC
    ("Incorrect. The published figures show a fall of a tenth.", "false"),
    ("ACCURATE WITH CONSIDERATION. Statistics about the period differ.", "mostly-true"),
    ("Mostly false. While the census shows a rise, the rate fell.", "mostly-false"),
    ("This is misleading. It's true that the total rose.", "misleading"), ("Unproven. This claim relies on one report.", "unsupported"),
    ("False.The space is missing.", "false"), ("False. Buttons were counted twice.", "false"),          # "but" inside a word holds nothing back
]

NOT_ON_THE_SCALE = [
    "Satire", "Labeled Satire", "Originated as Satire", "Outdated", "It's complicated", "Unfounded",
    "No Flip", "Half Flip", "Full Flop", "Miscaptioned", "Misattributed", "Correct Attribution", "Scam", "Legend",
    "Legit", "Fake", "Research In Progress",
    # no finding yet, or none given
    "Verdict Pending", "Unclear", "Not Yet Clear", "Too Soon to Tell", "Unknown. Travel is not affected so far.",
    "We Explain the Science", "We Review the Facts", "Timeline", "It's 37 Percent",
    # the evidence goes against the claim, but the wording does not say how far
    "Not What Data Show", "Experts Say That's Wrong", "Not Quite", "This is not quite right. The figure rose in one year.",
    # could sit in more than one place
    "Depends on the math", "Technically correct", "Elements are false", "Conspiracy theory",
    # The Washington Post: a claim repeated many times, not a point on its scale
    "Bottomless Pinocchio",
    # a listed label followed by anything but a full stop, or taken back straight after it
    "False, because the figures are for a different year.", "Accurate; however the true figure is closer to 56%.",
    "Correct - this target had been achieved.", "Partly False: They do have a stockpile", "True but misleading", "Misleading... or is it?",
    "The claim is accurate. However, the article leaves out the rate.", "True. But the rise began earlier.",
    "Accurate. Although the trend is clear, the total is not.",
    "Not true", "2/5", "",
]


@pytest.mark.parametrize("label, rating", MAPPED)
def test_each_mapped_label_lands_where_intended(checkers, label, rating):
    assert schema.norm_rating(label) == rating
    rec = one(checkers, reviewRating={"@type": "Rating", "alternateName": label})
    assert (rec["rating"], rec["rating_label"]) == (rating, label)      # the fact-checker's wording is kept as written


@pytest.mark.parametrize("label", NOT_ON_THE_SCALE)
def test_labels_off_the_scale_stay_unrated_with_the_wording_kept(checkers, label):
    assert schema.norm_rating(label) == "unrated"
    rec = one(checkers, reviewRating={"@type": "Rating", "alternateName": label})
    assert rec["rating"] == "unrated"
    if label and label != "2/5":
        assert rec["rating_label"] == label


def test_label_file_keeps_its_shape():
    doc = yaml.safe_load((ROOT / "pipeline" / "config" / "labels.yml").read_text(encoding="utf-8"))
    assert list(doc["ratings"]) == ["true", "mostly-true", "mixed", "misleading", "unsupported", "mostly-false", "false"]
    assert list(doc["ratings"]) + ["unrated"] == schema.RATINGS          # nothing is ever listed as unrated: that is what "not listed" means
    assert set(doc["statuses"]) >= {"kept", "partly-kept", "in-progress", "stalled", "broken", "not-rated"}
    where: dict = {}
    for rating, words in doc["ratings"].items():
        for w in words:
            key = cr.label_key(w)
            assert where.setdefault(key, rating) == rating, f"{w!r} is listed under two ratings"
            assert key and len(w) <= schema.LIMITS["label"], f"{w!r} could never match a stored label"
    assert (ROOT / "pipeline" / "config" / "labels.yml").read_text(encoding="utf-8").startswith("# How each source's own wording maps")


# ---------------------------------------------------------------- what is stored

def test_an_ordinary_review_gives_one_record_with_the_expected_fields(checkers):
    rec = one(checkers)
    assert rec["text"] == "The town built 300 homes last year."
    assert rec["speaker"] == "Alex Sample"
    assert (rec["said_on"], rec["reviewed_on"]) == ("2022-02-27", "2022-03-02")
    assert (rec["rating"], rec["rating_label"]) == ("mostly-false", "Mostly False")
    assert rec["title"] == "Did the town build 300 homes?"
    assert rec["url"] == "https://example.org/checks/homes"
    assert rec["via"] == "datacommons-feed"
    assert rec["licence"] == "https://creativecommons.org/licenses/by/4.0/"
    assert rec["person_id"] is None and rec["topics"] == [] and rec["area"] == "" and rec["context"] == ""
    assert schema.check_claim(rec) == []


def test_the_fact_checker_is_named_from_the_list_not_from_the_record(checkers):
    rec = one(checkers, author={"@type": "Organization", "name": "eXaMpLe FACTCHECK!!", "url": "https://example.net/"})
    assert (rec["checker"], rec["checker_site"], rec["country"]) == ("Example Fact Check", "example.org", "US")
    uk = one(checkers, url="https://WWW.FactCheck.Example/reviews/1")
    assert (uk["checker"], uk["checker_site"], uk["country"]) == ("Example Verify UK", "factcheck.example", "UK")


def test_nothing_outside_the_stored_fields_is_kept(checkers):
    body = "ARTICLE TEXT THAT MUST NEVER BE STORED. " * 30
    raw = review(reviewBody=body, articleBody=body, description=body, text=body, image="https://example.org/a.png",
                 keywords=["budget"], publisher={"@type": "Organization", "name": "P", "logo": "https://example.org/l.png"})
    raw["itemReviewed"].update({"appearance": [{"@type": "CreativeWork", "url": "https://example.net/speech", "text": body}],
                                "name": body, "reviewBody": body})
    raw["reviewRating"]["ratingExplanation"] = body
    (rec,) = cr.from_feed_review(raw, checkers)
    assert set(rec) == STORED | {"licence"}
    assert "ARTICLE TEXT" not in json.dumps(rec)
    assert "example.net" not in json.dumps(rec)           # where the claim appeared is not stored either
    (plain,) = cr.from_feed_review(review(sdLicense=DROP), checkers)
    assert set(plain) == STORED                           # no licence given: no licence field


def test_every_text_field_is_held_to_the_schema_limits(checkers):
    long = "word " * 400
    rec = one(checkers, claimReviewed=long, headline=long, sdLicense=long,
              reviewRating={"alternateName": long},
              itemReviewed={"author": {"name": long}, "datePublished": "2022-02-27"})
    assert len(rec["text"]) <= 400 and rec["text"].endswith("…")
    assert len(rec["title"]) <= 220 and len(rec["speaker"]) <= 120 and len(rec["rating_label"]) <= 80 and len(rec["licence"]) <= 200
    assert rec["rating"] == "unrated" and schema.check_claim(rec) == []


# ---------------------------------------------------------------- HTML

@pytest.mark.parametrize("raw, want", [
    ("<p>Crime &amp; disorder fell by 10&#37; <b>every</b> year<br/>since 2019.</p>", "Crime & disorder fell by 10% every year since 2019."),
    ("&lt;b&gt;Twice&lt;/b&gt; escaped &amp;amp; still clean", "Twice escaped & still clean"),
    ("Said &quot;no&quot;&nbsp;twice &#8211; then &lsquo;yes&rsquo;", "Said \"no\" twice – then ‘yes’"),
    ("Before<script>alert('x')</script>after <!-- hidden -->end", "Before after end"),
    ("<a href=\"https://example.net/\" onclick=\"x()\">Linked</a> words", "Linked words"),
    ("5 < 10 and 10 > 5", "5 < 10 and 10 > 5"),                       # not tags: left alone
    ("Spending rose <3% a year", "Spending rose <3% a year"),
    ("  several\n\n lines\tand\u00a0spaces \u200b ", "several lines and spaces"),
    ("Cafe\u0301 prices", "Café prices"),                               # one form of each accented letter
])
def test_html_tags_and_entities_are_stripped(checkers, raw, want):
    assert cr.tidy(raw) == want
    assert cr.tidy(cr.tidy(raw)) == want                                # cleaning twice changes nothing
    rec = one(checkers, claimReviewed=raw, headline=raw)
    assert rec["text"] == want and rec["title"] == want


def test_html_is_stripped_from_speaker_and_label_too(checkers):
    rec = one(checkers, itemReviewed={"author": {"name": "<span class=\"n\">Sam &amp; Pat Example</span>"}, "datePublished": "2022-02-27"},
              reviewRating={"alternateName": "<strong>False</strong>"})
    assert rec["speaker"] == "Sam & Pat Example"
    assert (rec["rating_label"], rec["rating"]) == ("False", "false")
    assert "<" not in json.dumps(rec)


# ---------------------------------------------------------------- dates

@pytest.mark.parametrize("reviewed, said, kept, why", [
    ("2016-01-01", None, True, ""),
    ("2015-12-31", None, False, "dated before 2016"),
    ("2015-12-31", "2015-12-30", False, "dated before 2016"),
    (None, "2015-12-30", False, "dated before 2016"),
    (None, None, False, "no usable date"),
    ("", "", False, "no usable date"),
    (None, "2016-01-01", True, ""),                # the review has no date but the claim is recent enough
    ("2015-12-31", "2016-01-01", True, ""),
    ("2017-01-10", "2012-03-03", True, ""),        # an old claim checked after the ledger starts
    ("07/10/2020", None, False, "no usable date"),  # 7 October or 10 July? not guessed
    ("07/10/2020", "2020-10-06", True, ""),
    ("2999-01-01", None, False, "no usable date"),  # a date in the future is a slip, not a date
    ("1900-01-01", "1899-01-01", False, "no usable date"),
    (1602028800, None, False, "no usable date"),    # a bare number is not read as a date
])
def test_the_2016_rule(checkers, reviewed, said, kept, why):
    tally = cr.Tally()
    raw = review(datePublished=DROP if reviewed is None else reviewed,
                 itemReviewed={"author": {"name": "Alex Sample"}, **({} if said is None else {"datePublished": said})})
    out = cr.from_feed_review(raw, checkers, tally)
    assert bool(out) is kept
    if kept:
        assert schema.check_claim(out[0]) == []
    else:
        assert [k for k in tally.skipped if k.startswith(why)] and sum(tally.skipped.values()) == 1


def test_both_reasons_for_dropping_on_date_are_counted_apart(checkers):
    tally = cr.Tally()
    cr.from_feed_review(review(datePublished="2014-02-02", itemReviewed=DROP), checkers, tally)
    cr.from_feed_review(review(datePublished=DROP, itemReviewed=DROP), checkers, tally)
    assert dict(tally.skipped) == {"dated before 2016": 1, "no usable date (neither the review nor the claim has one)": 1}


@pytest.mark.parametrize("value, want", [
    ("2020-10-07", "2020-10-07"), ("2020-10-07T23:59:59-05:00", "2020-10-07"), ("2020-10-07 20:05", "2020-10-07"),
    ("2020/10/07", "2020-10-07"), ("2020.10.7", "2020-10-07"), ("20201007", "2020-10-07"),
    ("7 October 2020", "2020-10-07"), ("7th Oct 2020", "2020-10-07"), ("October 7, 2020", "2020-10-07"),
    ("Oct. 7, 2020", "2020-10-07"), ("Wed, 07 Oct 2020 10:00:00 GMT", "2020-10-07"),
    ({"@type": "Date", "@value": "2020-10-07"}, "2020-10-07"), (["2020-10-07"], "2020-10-07"),
    ("07/10/2020", ""), ("10-07-2020", ""), ("2020-13-45", ""), ("2020-02-30", ""), ("yesterday", ""),
    ("2020", ""), ("", ""), (None, ""), (True, ""), (20201007, ""), ({}, ""), ("0001-01-01", ""), ("1955-12-31", ""),
])
def test_only_dates_with_one_meaning_are_read(value, want):
    assert cr.read_date(value)[0] == want
    assert (cr.read_date(value)[1] == "") is bool(want)


FC, WAPO = "https://www.factcheck.org", "https://www.washingtonpost.com"


@pytest.mark.parametrize("url, dated, stored, note", [
    (f"{FC}/2021/10/a-check/", DROP, "2021-10", "review date missing: month taken from the address"),       # never a made-up day
    (f"{FC}/2021/10/a-check/", "", "2021-10", "review date missing: month taken from the address"),
    (f"{FC}/2021/10/a-check/", "07/10/2021", "2021-10", "review date not understood: month taken from the address"),
    (f"{FC}/2021/10/a-check/", "2021-11-02", "2021-11-02", ""),                                             # the metadata's own date comes first
    (f"{WAPO}/politics/2021/07/16/a-check/", DROP, "2021-07-16", "review date missing: day taken from the address"),
    (f"{WAPO}/news/fact-checker/wp/2016/01/22/a-check/", None, "2016-01-22", "review date missing: day taken from the address"),
    (f"{WAPO}/politics/2021/07/16/a-check/", "2021-07-17", "2021-07-17", ""),
    (f"{WAPO}/politics/fact-checker/", DROP, "", ""),                                                       # no date in the address
    (f"{WAPO}/politics/2021/02/30/a-check/", DROP, "", ""),                                                 # not a real day
    (f"{FC}/2021/13/a-check/", DROP, "", ""), (f"{FC}/2999/01/a-check/", DROP, "", ""),                     # not a real month, not yet
    ("https://www.usatoday.com/story/news/factcheck/2021/01/05/a-check/1234/", DROP, "", ""),               # only the two whose addresses are known
])
def test_a_review_with_no_date_takes_the_one_its_address_prints(real, url, dated, stored, note):
    tally = cr.Tally()
    (rec,) = cr.from_feed_review(review(url=url, datePublished=dated), real, tally)
    assert rec["reviewed_on"] == stored and schema.check_claim(rec) == []
    assert [k for k in tally.oddities if "address" in k] == ([note] if note else [])
    assert not any(k.startswith("review date") and "left empty" in k for k in tally.oddities)


@pytest.mark.parametrize("url, said, kept", [
    (f"{FC}/2016/01/a-check/", None, True),                 # the ledger starts with January 2016, and a month alone is enough to tell
    (f"{FC}/2015/12/a-check/", None, False),
    (f"{FC}/2015/12/a-check/", "2016-01-02", True),
    (f"{WAPO}/politics/2016/01/01/a-check/", None, True),
    (f"{WAPO}/politics/2015/12/31/a-check/", None, False),
])
def test_the_2016_rule_reads_the_address_too(real, url, said, kept):
    tally = cr.Tally()
    out = cr.from_feed_review(review(url=url, datePublished=DROP, itemReviewed={"author": {"name": "Alex Sample"}, **({"datePublished": said} if said else {})}), real, tally)
    assert bool(out) is kept and dict(tally.skipped) == ({} if kept else {"dated before 2016": 1})


@pytest.mark.parametrize("url, kept", [
    (f"{FC}/es/2021/10/una-verificacion/", False), ("http://factcheck.org/es/2021/10/una-verificacion/", False), (f"{FC}/ES/2021/10/x/", False),
    (f"{FC}/2021/10/a-check/", True), (f"{FC}/2021/10/es/", True),
    (f"{WAPO}/es/politics/2021/07/16/a-check/", True),       # the rule is about FactCheck.org's own Spanish pages
])
def test_spanish_translations_of_english_checks_are_left_out_and_counted(real, url, kept):
    tally = cr.Tally()
    api = cr.from_api_claim(api_claim(claimReview=[{"url": url, "reviewDate": "2021-10-05", "textualRating": "Falso"}]), real, tally)
    feed = cr.from_feed_review(review(url=url), real, tally)
    assert (bool(api), bool(feed)) == (kept, kept)
    assert dict(tally.skipped) == ({} if kept else {cr.TRANSLATION: 2}) and tally.samples == []


def test_a_date_is_stored_as_written_with_no_time_zone_shift(checkers):
    rec = one(checkers, datePublished="2022-03-02T23:30:00-08:00")
    assert rec["reviewed_on"] == "2022-03-02"


# ---------------------------------------------------------------- language

@pytest.mark.parametrize("value, kept", [
    (DROP, True), (None, True), ("", True), ("und", True), ("en", True), ("EN", True), ("en-GB", True), ("en_US", True),
    ("English", True), ("eng", True), ({"@type": "Language", "name": "English"}, True),
    ({"@type": "Language", "alternateName": "en"}, True), (["es", "en"], True),
    ("es", False), ("fr-FR", False), ("Español", False), ({"@type": "Language", "name": "Spanish", "alternateName": "es"}, False),
    (["es", "pt"], False),
])
def test_a_record_is_skipped_only_when_a_language_field_says_it_is_not_english(checkers, value, kept):
    tally = cr.Tally()
    out = cr.from_feed_review(review(inLanguage=value), checkers, tally)
    assert bool(out) is kept
    assert dict(tally.skipped) == ({} if kept else {"not in English": 1})


# ---------------------------------------------------------------- shapes that are not as documented

def test_rating_as_only_a_number_gets_no_label(checkers):
    for rating in ({"ratingValue": 4, "bestRating": 5, "worstRating": 1}, {"ratingValue": "1"}, {"alternateName": "3"},
                   {"alternateName": "4/5", "ratingValue": 4}, {"alternateName": 2}, {"alternateName": "", "name": None, "ratingValue": 5}):
        tally = cr.Tally()
        (rec,) = cr.from_feed_review(review(reviewRating=rating), checkers, tally)
        assert (rec["rating"], rec["rating_label"]) == ("unrated", ""), rating
        assert tally.oddities["rating given only as a number: no label kept"] == 1, rating
        assert schema.check_claim(rec) == []


@pytest.mark.parametrize("rating, label, common_rating", [
    ({"alternateName": "False", "name": "Something else"}, "False", "false"),     # alternateName comes first
    ({"alternateName": "", "name": "Half True"}, "Half True", "mixed"),            # then name
    ({"alternateName": None, "name": "Half True"}, "Half True", "mixed"),
    ({"name": "True"}, "True", "true"),
    ({"alternateName": ["Mostly True", "ignored"]}, "Mostly True", "mostly-true"),  # a list: its first text
    ({"alternateName": {"@value": "False"}}, "False", "false"),
    ({"alternate_name": "False"}, "False", "false"),
    ({"properties": {"alternateName": "False"}}, "False", "false"),
    ("Mostly False", "Mostly False", "mostly-false"),                               # the whole rating is a string
    ([{"alternateName": "True"}], "True", "true"),
    (None, "", "unrated"), ({}, "", "unrated"), ([], "", "unrated"), (7, "", "unrated"), (True, "", "unrated"),
])
def test_the_rating_label_whatever_shape_it_comes_in(checkers, rating, label, common_rating):
    rec = one(checkers, reviewRating=rating)
    assert (rec["rating_label"], rec["rating"]) == (label, common_rating)


@pytest.mark.parametrize("claim, speaker, said", [
    ({"author": {"name": "Alex Sample"}, "datePublished": "2022-02-27"}, "Alex Sample", "2022-02-27"),
    ({"author": "Alex Sample"}, "Alex Sample", ""),
    ({"author": [{"name": "Alex Sample"}, {"name": "Pat Example"}, {"name": "ALEX SAMPLE"}]}, "Alex Sample, Pat Example", ""),
    ({"author": {"name": ["Alex Sample"]}}, "Alex Sample", ""),
    ({"author": {"name": "https://example.net/profile/123"}}, "", ""),              # an address is not a name
    ({"author": {"@type": "Person"}}, "", ""), ({"author": None}, "", ""), ({"author": 5}, "", ""), ({}, "", ""),
    ([{"author": {"name": "First Claim"}, "datePublished": "2022-01-05"}, {"author": {"name": "Second"}}], "First Claim", "2022-01-05"),
    ("a string where the claim should be", "", ""), (None, "", ""), (12, "", ""), ([], "", ""),
    ({"Author": {"Name": "Alex Sample"}, "date_published": "2022-02-27"}, "Alex Sample", "2022-02-27"),
])
def test_the_speaker_and_claim_date_whatever_shape_they_come_in(checkers, claim, speaker, said):
    rec = one(checkers, itemReviewed=claim)
    assert (rec["speaker"], rec["said_on"]) == (speaker, said)


@pytest.mark.parametrize("changes, reason", [
    ({"url": DROP}, "review has no web address"),
    ({"url": ""}, "review has no web address"),
    ({"url": None}, "review has no web address"),
    ({"url": 5}, "review has no web address"),
    ({"url": "ftp://example.org/checks/1"}, "review's web address is not http(s)"),
    ({"url": "javascript:alert(1)"}, "review's web address is not http(s)"),
    ({"url": "/checks/relative"}, "review's web address is not http(s)"),
    ({"url": "https://example.org/a b"}, "review's web address is not http(s)"),
    ({"url": "https://example.net/checks/1"}, "site is not in checkers.yml"),
    ({"claimReviewed": DROP}, "no claim text"),
    ({"claimReviewed": "   "}, "no claim text"),
    ({"claimReviewed": "<p>&nbsp;</p>"}, "no claim text"),
    ({"claimReviewed": "…?!"}, "no claim text"),
    ({"claimReviewed": []}, "no claim text"),
    ({"claimReviewed": 12}, "no claim text"),
    ({"claimReviewed": DROP, "@type": "MediaReview"}, "not a ClaimReview (other @type, no claimReviewed)"),
    ({"claimReviewed": DROP, "@type": DROP}, "not a ClaimReview (no @type, no claimReviewed)"),
])
def test_a_record_that_cannot_be_used_is_skipped_and_counted(checkers, changes, reason):
    tally = cr.Tally()
    assert cr.from_feed_review(review(**changes), checkers, tally) == []
    assert dict(tally.skipped) == {reason: 1}


def test_the_review_address_is_never_taken_from_anywhere_else(checkers):
    """No url on the review means no record, even when the feed entry around it has one."""
    tally = cr.Tally()
    entry = {"@type": "DataFeedItem", "url": "https://example.org/checks/homes", "item": [review(url=DROP, mainEntityOfPage="https://example.org/checks/homes")]}
    assert cr.from_feed_element(entry, checkers, tally) == []
    assert tally.skipped["review has no web address"] == 1
    assert tally.oddities["review has no url of its own; the feed entry has one (not used)"] == 1


@pytest.mark.parametrize("variant", [
    {"claim_reviewed": "The town built 300 homes last year."},
    {"ClaimReviewed": "The town built 300 homes last year."},
    {"schema:claimReviewed": "The town built 300 homes last year."},
    {"http://schema.org/claimReviewed": "The town built 300 homes last year."},
    {"claimReviewed": {"@value": "The town built 300 homes last year."}},
    {"claimReviewed": ["The town built 300 homes last year."]},
    {"properties": {"claimReviewed": "The town built 300 homes last year."}},
])
def test_near_variant_spellings_of_a_key_are_read(checkers, variant):
    rec = one(checkers, **{"claimReviewed": DROP, **variant})
    assert rec["text"] == "The town built 300 homes last year."
    assert rec["id"] == one(checkers)["id"]


def test_other_variant_keys_at_every_level(checkers):
    raw = {"type": "ClaimReview", "URL": "https://example.org/checks/homes", "claim_reviewed": "The town built 300 homes last year.",
           "date_published": "2022-03-02", "Headline": "Did the town build 300 homes?", "in_language": "en",
           "item_reviewed": {"Author": {"Name": "Alex Sample"}, "DatePublished": "2022-02-27"},
           "review_rating": {"AlternateName": "Mostly False"}, "sdLicence": {"url": "https://creativecommons.org/licenses/by/4.0/"}}
    (rec,) = cr.from_feed_review(raw, checkers)
    want = one(checkers)
    assert {k: rec[k] for k in STORED - {"retrieved"}} == {k: want[k] for k in STORED - {"retrieved"}}
    assert rec["licence"] == want["licence"]


def test_a_review_of_several_claims_gives_one_record_each(checkers):
    out = cr.from_feed_review(review(claimReviewed=["First claim here.", "Second claim here.", "first claim here"]), checkers)
    assert [r["text"] for r in out] == ["First claim here.", "Second claim here."]
    assert len({r["id"] for r in out}) == 2 and {r["url"] for r in out} == {"https://example.org/checks/homes"}


@pytest.mark.parametrize("element, shape, skipped", [
    ({"@type": "DataFeedItem", "item": None}, "null", "feed entry has no item (null)"),
    ({"@type": "DataFeedItem"}, "missing", "feed entry has no item (missing)"),
    ({"@type": "DataFeedItem", "item": []}, "list of 0", "feed entry has no item (empty list)"),
    ({"@type": "DataFeedItem", "item": "text"}, "text", "item is text, not an object or a list"),
    ({"@type": "DataFeedItem", "item": 3}, "a number", "item is a number, not an object or a list"),
    ({"@type": "DataFeedItem", "item": [None]}, "list of 1", "entry in item is null"),
    ({"@type": "DataFeedItem", "item": ["x"]}, "list of 1", "entry in item is text, not an object"),
    ({"@type": "DataFeedItem", "item": [[1, 2]]}, "list of 1", "entry in item is a list, not an object"),
    ("just a string", "entry is text", "feed entry is text, not an object"),
    (None, "entry is null", "feed entry is null, not an object"),
    ([1, 2], "entry is a list", "feed entry is a list, not an object"),
    (3.5, "entry is a number", "feed entry is a number, not an object"),
])
def test_feed_entries_of_every_shape_are_counted_not_crashed_on(checkers, element, shape, skipped):
    tally = cr.Tally()
    assert cr.from_feed_element(element, checkers, tally) == []
    assert dict(tally.item_shapes) == {shape: 1}
    assert dict(tally.skipped) == {skipped: 1}


def test_item_may_be_a_list_one_object_or_absent_around_a_bare_review(checkers):
    want = one(checkers)["id"]
    for element, shape in (({"@type": "DataFeedItem", "item": [review()]}, "list of 1"),
                           ({"@type": "DataFeedItem", "item": review()}, "one object"),
                           ({"@type": "DataFeedItem", "items": [review()]}, "list of 1"),
                           ({"@type": "DataFeedItem", "Item": [None, review(), "x"]}, "list of 3"),
                           (review(), "entry is itself a ClaimReview")):
        tally = cr.Tally()
        out = cr.from_feed_element(element, checkers, tally)
        assert [r["id"] for r in out] == [want], shape
        assert dict(tally.item_shapes) == {shape: 1}


def test_garbage_never_raises(checkers):
    deep: dict = {}
    node = deep
    for _ in range(60):
        node["itemReviewed"] = {}
        node = node["itemReviewed"]
    junk = [None, 0, -1, 1e308, True, "", "x" * 100000, [], [[]], {}, {"": ""}, {"item": {"item": {"item": []}}},
            {"item": [{"@type": 5, "claimReviewed": {"a": {"b": {"c": [1, 2, {"d": None}]}}}, "url": ["https://example.org/x", 3]}]},
            {"item": [{"claimReviewed": "x", "url": "https://example.org/x", "datePublished": {"@value": ["2020-01-01"]},
                       "reviewRating": [None, 5, {"alternateName": [None, {"@value": "False"}]}],
                       "itemReviewed": [None, 3, {"author": [None, 4, "", {"name": {"@value": "Deep Name"}}]}], "inLanguage": [None, 3]}]},
            {"item": [deep, {"url": "https://[bad", "claimReviewed": "x"}, {"url": "https://example.org:99999/x", "claimReviewed": "x"}]},
            {"properties": {"properties": {"properties": {}}}}, {"@type": ["ClaimReview"], "properties": "not an object"}]
    tally = cr.Tally()
    for j in junk:
        for r in cr.from_feed_element(j, checkers, tally) + cr.from_api_claim(j, checkers, tally):
            assert schema.check_claim(r) == []
    assert len(tally.samples) <= cr.MAX_SAMPLES
    assert len(json.dumps(tally.samples)) < 30000          # the 100,000-character string was cut short


def test_samples_are_capped_per_reason_and_in_all(checkers):
    tally = cr.Tally()
    for i in range(50):
        cr.from_feed_review(review(url=DROP, claimReviewed=f"claim {i}"), checkers, tally)
    assert tally.skipped["review has no web address"] == 50 and len(tally.samples) == cr.SAMPLES_PER_REASON
    for i in range(200):
        tally.skip(f"reason {i}", {"n": i})
    assert len(tally.samples) == cr.MAX_SAMPLES


def test_key_paths_name_every_value_and_its_kind():
    paths = cr.key_paths({"a": "x", "b": {"c": 1, "d": None, "e": [], "f": [{"g": True}, {"g": False, "h": ""}]}, "i": {}})
    assert paths == {"a:text", "b.c:number", "b.d:null", "b.e:empty list", "b.f[].g:true/false", "b.f[].h:empty text", "i:empty object"}


# ---------------------------------------------------------------- web addresses and ids

@pytest.mark.parametrize("raw, stored", [
    ("https://example.org/checks/homes", "https://example.org/checks/homes"),
    ("  HTTPS://Example.ORG/checks/homes#verdict ", "https://example.org/checks/homes"),
    ("https://example.org:443/checks/homes?utm_source=feed&utm_medium=x&fbclid=abc", "https://example.org/checks/homes"),
    ("https://example.org/checks/homes?id=7&amp;utm_campaign=x", "https://example.org/checks/homes?id=7"),
    ("https://user:secret@example.org/checks/homes", "https://example.org/checks/homes"),
    # left as published, because the other form may not work on every site
    ("http://www.example.org/checks/homes/", "http://www.example.org/checks/homes/"),
    ("https://example.org:8443/Checks/Homes?Page=2", "https://example.org:8443/Checks/Homes?Page=2"),
])
def test_the_stored_address_changes_only_in_ways_that_cannot_break_the_link(raw, stored):
    assert cr.url_canon(raw) == stored
    assert cr.url_canon(cr.url_canon(raw)) == stored


def test_the_id_is_the_one_schema_builds_from_address_and_claim_text(checkers):
    rec = one(checkers)
    assert rec["id"] == common.make_id("c", "https://example.org/checks/homes", "the town built 300 homes last year.")
    again = schema.claim(text=rec["text"], speaker="", rating_label="", checker="x", url=rec["url"])
    assert again["id"] == rec["id"]                       # only the address and the text decide the id


def api_claim(**changes) -> dict:
    """The same fact-check as review(), as the Google API would return it."""
    c = {"text": "The town built 300 homes last year.", "claimant": "Alex Sample", "claimDate": "2022-02-27T00:00:00Z",
         "claimReview": [{"publisher": {"name": "Typed By Google", "site": "example.org"}, "url": "https://example.org/checks/homes",
                          "title": "Did the town build 300 homes?", "reviewDate": "2022-03-02T00:00:00Z",
                          "textualRating": "Mostly False", "languageCode": "en"}]}
    c.update(changes)
    return c


def test_the_same_fact_check_gets_the_same_id_from_either_channel(checkers):
    feed = one(checkers)
    (api,) = cr.from_api_claim(api_claim(), checkers)
    assert api["id"] == feed["id"]
    same = STORED - {"via", "retrieved"}
    assert {k: api[k] for k in same} == {k: feed[k] for k in same}
    assert (feed["via"], api["via"]) == ("datacommons-feed", "google-factcheck-api")
    assert "licence" not in api


@pytest.mark.parametrize("feed_changes, api_changes", [
    ({"claimReviewed": "<p>The town built 300&nbsp;homes last year.</p>"}, {}),                     # markup in one channel only
    ({"claimReviewed": "  The town built 300 homes\n last year.  "}, {}),                           # spacing
    ({"url": "https://EXAMPLE.org/checks/homes#top"}, {}),                                          # case of the host, a fragment
    ({"url": "https://example.org/checks/homes?utm_source=feed"}, {}),                              # a tracking tag
    ({"claimReviewed": "THE TOWN BUILT 300 HOMES LAST YEAR."}, {}),                                 # schema lower-cases the text for the id
])
def test_the_id_survives_harmless_differences_between_the_channels(checkers, feed_changes, api_changes):
    feed = one(checkers, **feed_changes)
    (api,) = cr.from_api_claim(api_claim(**api_changes), checkers)
    assert feed["id"] == api["id"]


@pytest.mark.parametrize("url, text", [
    ("http://example.org/checks/homes", "The town built 300 homes last year."),          # http for https
    ("https://www.example.org/checks/homes", "The town built 300 homes last year."),     # www
    ("https://example.org/checks/homes/", "The town built 300 homes last year."),        # a last slash
    ("https://example.org/checks/homes", "The town built 300 homes last year"),          # no full stop
    ("https://example.org/checks/homes", "“The town built 300 homes last year.”"),        # quote marks
    ("HTTP://WWW.EXAMPLE.ORG/checks/homes/", "the town built  300 homes — last year"),
])
def test_looser_differences_share_a_key_so_the_merge_can_still_pair_them(checkers, url, text):
    feed = one(checkers)
    (api,) = cr.from_api_claim(api_claim(text=text, claimReview=[{"url": url, "reviewDate": "2022-03-02"}]), checkers)
    assert cr.dedupe_key(api) == cr.dedupe_key(feed)


@pytest.mark.parametrize("url, text", [
    ("https://example.org/checks/homes-2", "The town built 300 homes last year."),       # another review
    ("https://example.org/checks/homes", "The town built 3000 homes last year."),        # another claim
    ("https://example.org/Checks/Homes", "The town built 300 homes last year."),         # paths are case-sensitive
    ("https://example.org/checks/homes?page=2", "The town built 300 homes last year."),
])
def test_real_differences_never_share_a_key(checkers, url, text):
    (other,) = cr.from_api_claim(api_claim(text=text, claimReview=[{"url": url, "reviewDate": "2022-03-02"}]), checkers)
    assert cr.dedupe_key(other) != cr.dedupe_key(one(checkers))
    assert other["id"] != one(checkers)["id"]


# ---------------------------------------------------------------- the API form

def load_api(name: str) -> list:
    return json.loads((FIX / name).read_text(encoding="utf-8"))["claims"]


def test_api_page_one(checkers):
    tally = cr.Tally()
    out = [r for c in load_api("api_example_org_page1.json") for r in cr.from_api_claim(c, checkers, tally)]
    got = {r["url"].rsplit("/checks/", 1)[-1]: r for r in out}
    assert list(got) == ["bridge-cost", "single-object/", "api-only-homes", "api-two-reviews", "api-review-not-a-list"]
    assert all(schema.check_claim(r) == [] and set(r) == STORED and r["via"] == "google-factcheck-api" for r in out)
    assert all((r["checker"], r["country"]) == ("Example Fact Check", "US") for r in out)

    bridge = got["bridge-cost"]
    assert (bridge["speaker"], bridge["said_on"], bridge["reviewed_on"]) == ("Alex Sample", "2021-02-20", "2021-03-01")
    assert (bridge["rating"], bridge["rating_label"]) == ("false", "False")
    assert bridge["title"] == "No, the bridge did not cost twice the promised sum"
    assert (got["single-object/"]["rating"], got["single-object/"]["rating_label"]) == ("mostly-true", "MOSTLY TRUE")
    assert (got["api-only-homes"]["rating"], got["api-only-homes"]["rating_label"]) == ("false", "FALSE")
    sold = got["api-review-not-a-list"]                    # claimReview was one object, with HTML in every field
    assert (sold["text"], sold["speaker"], sold["title"]) == ("The town hall was sold for £1.", "Sam Example", "Was the town hall sold for £1?")
    assert (sold["rating"], sold["rating_label"]) == ("false", "Pants on Fire")

    assert dict(tally.skipped) == {"site is not in checkers.yml": 1, "not in English": 1, "claim has no review": 1}
    assert dict(tally.unlisted_sites) == {"example.net": 1}
    assert tally.oddities["claimReview is one object, not a list"] == 1
    assert [s["why"] for s in tally.samples] == ["claim has no review"]


def test_api_page_two(checkers):
    tally = cr.Tally()
    out = [r for c in load_api("api_example_org_page2.json") for r in cr.from_api_claim(c, checkers, tally)]
    got = {r["url"].rsplit("/checks/", 1)[-1]: r for r in out}
    assert list(got) == ["api-free-text-verdict", "api-number-rating"]
    verdict = got["api-free-text-verdict"]                 # the label comes first and is explained after: the label counts, the wording is kept
    assert verdict["rating"] == "false" and verdict["rating_label"].startswith("Incorrect. The published figures show")
    assert len(verdict["rating_label"]) <= 80 and verdict["rating_label"].endswith("…")
    number = got["api-number-rating"]
    assert (number["rating"], number["rating_label"], number["speaker"], number["said_on"]) == ("unrated", "", "", "")
    assert dict(tally.skipped) == {"dated before 2016": 1, "claim is text, not an object": 1}
    assert all(schema.check_claim(r) == [] for r in out)


def test_api_record_from_a_uk_fact_checker(checkers):
    (rec,) = [r for c in load_api("api_factcheck_example.json") for r in cr.from_api_claim(c, checkers)]
    assert (rec["checker"], rec["checker_site"], rec["country"]) == ("Example Verify UK", "factcheck.example", "UK")
    assert (rec["rating"], rec["rating_label"], rec["reviewed_on"]) == ("true", "Accurate", "2024-07-03")


def test_summarise_counts_what_was_kept(checkers):
    tally = cr.Tally()
    records = [one(checkers, reviewRating={"alternateName": label}, url=f"https://example.org/checks/{i}")
               for i, label in enumerate(["False", "Misleading", "Unclear", "Unclear", "Not Quite", "", "True", "No Evidence"])]
    records.append(one(checkers, url="https://factcheck.example/reviews/9"))
    cr.summarise(records, tally)
    assert dict(tally.by_checker) == {"Example Fact Check": 8, "Example Verify UK": 1}
    assert dict(tally.ratings) == {"false": 1, "misleading": 1, "unsupported": 1, "unrated": 4, "true": 1, "mostly-false": 1}
    assert dict(tally.unmapped) == {"Unclear": 2, "Not Quite": 1}               # an empty label is not a label to map

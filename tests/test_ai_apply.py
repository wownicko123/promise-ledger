"""Apply is the gate: one test per rule in pipeline/AI.md, a good item accepted and each kind of bad
item rejected with a clear reason. Every name, figure and quotation here is invented."""
import json
import shutil
from pathlib import Path

import pytest
import yaml

import ai_apply
import common
import ledger as ledger_store
import schema

REAL_CONFIG = Path(__file__).resolve().parent.parent / "pipeline" / "config"
IV = "iv_0123456789ab"
DOC = "https://documents.invented.example/programme-2024"
MODEL = "Claude scheduled session (invented-model)"
OK_WHY = "The invented statistics office figure for October 2026 was 4.2%, as stated."
DOC_TEXT = ("Invented programme for government. " + "Invented filler sentence about nothing in particular. " * 12 +
            "Invented pledge: we will recruit 500 more invented teachers by 2028. We will not raise the invented tax on working people, "
            "and we will protect the invented health service and abolish invented waiting lists for good. " +
            " ".join(f"Invented pledge number {n}: we will do invented thing {n}." for n in range(4)) +
            " Invented padding. " * 120 + "Invented closing pledge: we will plant one million invented trees in every invented county.")


# ---------------------------------------------------------------- a small invented ledger

def series(key, units, points, **extra):
    return {"key": key, "country": "UK", "geography": "United Kingdom", "name": f"Invented {key}", "topic": "Jobs",
            "publisher": "Invented statistics office", "page_url": f"https://statistics.invented.example/{key}",
            "units": units, "frequency": "monthly", "caveats": "Invented caveat.", "aliases": [key], "points": points, **extra}


def cand(cid, rating, label):
    return {"claim_id": cid, "sim": 0.9, "text": f"Invented claim {cid} about unemployment", "speaker": "Invented Speaker",
            "rating": rating, "rating_label": label, "checker": "Invented Checker",
            "url": f"https://checker.invented.example/{cid}", "reviewed_on": "2026-10-01"}


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "today", lambda: "2026-12-24")
    monkeypatch.setattr(common, "ROOT", tmp_path)
    ledger, config = tmp_path / "ledger", tmp_path / "config"
    config.mkdir()
    (tmp_path / "invented-programme.txt").write_text(DOC_TEXT, encoding="utf-8")
    for name in ("ai.yml", "evidence_domains.yml"):
        shutil.copy(REAL_CONFIG / name, config / name)
    (config / "checkers.yml").write_text(yaml.safe_dump({"checkers": [{"name": "Invented Checker", "sites": ["checker.invented.example"], "country": "UK"}]}))
    (config / "governments.yml").write_text(yaml.safe_dump([
        {"key": "uk-invented", "country": "UK", "label": "Invented 2024 to now", "leader": "Invented Leader", "party": "Lab", "start": "2024-07-05", "end": ""},
        {"key": "us-invented", "country": "US", "label": "Invented US", "leader": "Invented President", "party": "D", "start": "2021-01-20", "end": ""}]))
    (config / "documents.yml").write_text(yaml.safe_dump([{"url": DOC, "country": "UK", "gov": "uk-invented", "title": "Invented programme 2024",
                                                           "made_by": "Invented Party", "date": "2024-06-13", "text": "invented-programme.txt"}]))
    (config / "topics.yml").write_text(yaml.safe_dump({"topics": [{"name": "Health", "keywords": ["nhs"]}, {"name": "Other", "keywords": []}]}))

    common.write_json(ledger / "series" / "invented-uk-unemployment.json", series(
        "invented-uk-unemployment", "%", [["2025-10", 4.6], ["2026-09", 4.3], ["2026-10", 4.2], ["2026-11", 4.4]]))
    common.write_json(ledger / "series" / "invented-uk-homes.json", series(
        "invented-uk-homes", "thousand", [["2025", 198.5]], frequency="annual"))
    statements = [
        {"i": 0, "t": 12.5, "speaker": "Invented Speaker", "text": "Invented claim: unemployment is 4.2 per cent, the lowest on record."},
        {"i": 1, "t": 20.0, "speaker": "Invented Speaker", "text": "Invented remark: I enjoy a walk in the hills."},
        {"i": 2, "speaker": "Invented Speaker", "text": "Invented claim: we built 200,000 homes last year."},
    ]
    digest = "d" * 40
    work = {"id": IV, "title": "Invented interview", "date": "2026-11-30", "outlet": "Invented Outlet",
            "source_url": "https://www.gov.uk/government/speeches/invented", "licence": "open", "country": "UK", "digest": digest,
            "speakers": [{"name": "Invented Speaker", "person_id": None}],
            "statements": [
                {**statements[0], "has_figure": True,
                 "candidates": [cand("c_aaaaaaaaaaaa", "true", "True"), cand("c_bbbbbbbbbbbb", "false", "False"), cand("c_cccccccccccc", "mixed", "Half True")],
                 "series": [{"key": "invented-uk-unemployment", "name": "Invented", "units": "%", "page_url": "https://statistics.invented.example/invented-uk-unemployment",
                             "at_date": ["2026-10", 4.2], "year_earlier": ["2025-10", 4.6], "latest": ["2026-11", 4.4], "caveats": ""}]},
                {**statements[1], "has_figure": False, "candidates": [], "series": []},
                {**statements[2], "has_figure": True, "candidates": [],
                 "series": [{"key": "invented-uk-homes", "name": "Invented homes", "units": "thousand", "page_url": "https://statistics.invented.example/invented-uk-homes",
                             "at_date": ["2025", 198.5], "year_earlier": None, "latest": ["2025", 198.5], "caveats": ""}]}]}
    common.write_json(ledger / "ai" / "work" / "interviews" / f"{IV}.json", work)
    common.write_json(ledger / "transcripts" / f"{IV}.json", {"id": IV, "digest": digest, "statements": statements})

    class Box:
        pass
    b = Box()
    b.ledger, b.config, b.digest, b.work = ledger, config, digest, work
    return b


def run(box, check=False, http=None):
    return ai_apply.apply(box.ledger, box.config, check, http)


def put_interview(box, statements, **top):
    common.write_json(box.ledger / "ai" / "inbox" / "interviews" / f"{IV}.json",
                      {"id": IV, "model": MODEL, "digest": box.digest, "statements": statements, **top})


def one(box, statement, **top):
    """Apply a single finding and return (published statement or None, rejection reasons)."""
    put_interview(box, [statement], **top)
    code, _ = run(box)
    assert code == 0
    rec = common.read_json(box.ledger / "interviews" / f"{IV}.json")
    reasons = [r["reason"] for r in common.read_jsonl(box.ledger / "ai" / "rejected.jsonl")]
    st = next((s for s in rec["statements"] if s["i"] == statement["i"]), None) if rec else None
    return st, reasons


def good(**over):
    base = {"i": 0, "checkworthy": True, "verdict": "supported", "confidence": 0.8, "why": OK_WHY,
            "data": [{"series": "invented-uk-unemployment", "claimed": 4.2, "period": "2026-10"}]}
    base.update(over)
    return base


# ---------------------------------------------------------------- interviews: accepted

def test_good_statement_is_published_with_code_made_figures_and_stamp(box):
    put_interview(box, [good(matches=["c_aaaaaaaaaaaa"], evidence=[{"title": "Invented labour market release", "url": "https://www.ons.gov.uk/invented", "kind": "official"}])],
                  summary="Invented Speaker was interviewed by Invented Outlet. 1 statement was checked and it was supported.")
    code, line = run(box)
    assert code == 0 and line["interviews"]["accepted"] == 1 and line["interviews"]["rejected"] == 0
    rec = common.read_json(box.ledger / "interviews" / f"{IV}.json")
    assert rec["licence"] == "open" and rec["model"] == MODEL and rec["summary"].startswith("Invented Speaker")
    assert [s["checkworthy"] for s in rec["statements"]] == [True, False, False]     # unlisted statements are not checkworthy
    assert rec["statements"][1]["ai"] is None and rec["statements"][1]["matches"] == []
    st = rec["statements"][0]
    assert st["t"] == 12.5 and st["matches"][0]["claim_id"] == "c_aaaaaaaaaaaa" and st["matches"][0]["rating"] == "true"
    ai = st["ai"]
    assert (ai["verdict"], ai["model"], ai["run"], ai["reviewed"], ai["confidence"]) == ("supported", MODEL, "2026-12-24", False, 0.8)
    kinds = [e["kind"] for e in ai["evidence"]]
    assert kinds == ["official-data", "fact-check", "official"]
    data = ai["evidence"][0]["data"]
    assert data == {"series": "invented-uk-unemployment", "claimed": 4.2, "published": 4.2, "unit": "%", "period": "2026-10", "tolerance": 0.15, "agrees": True}
    assert ai["evidence"][0]["url"] == "https://statistics.invented.example/invented-uk-unemployment"
    for s in rec["statements"]:
        assert schema.check_ai_statement(s) == []
    # the inbox file is gone and the run is on the record
    assert not (box.ledger / "ai" / "inbox" / "interviews" / f"{IV}.json").exists()
    assert len(common.read_jsonl(box.ledger / "ai" / "runs.jsonl")) == 1


def test_confidence_is_clamped_and_no_evidence_needs_no_support(box):
    st, reasons = one(box, {"i": 1, "verdict": "no-evidence", "confidence": 7, "why": "Nothing found settles this invented remark."})
    assert reasons == [] and st["ai"]["verdict"] == "no-evidence" and st["ai"]["confidence"] == 1.0 and st["ai"]["evidence"] == []


def test_published_figure_decides_agreement_not_the_model(box):
    # the speaker's 4.2 is set against September's 4.3: within 0.15 points, so it agrees
    st, _ = one(box, good(data=[{"series": "invented-uk-unemployment", "claimed": 4.2, "period": "2026-09"}]))
    assert st["ai"]["evidence"][0]["data"]["agrees"] is True and st["ai"]["evidence"][0]["data"]["published"] == 4.3


def test_claimed_figure_is_converted_to_the_series_units(box):
    st, reasons = one(box, {"i": 2, "verdict": "supported", "why": "The invented annual figure was 198,500 homes.",
                            "data": [{"series": "invented-uk-homes", "claimed": 200000, "period": "2025"}]})
    assert reasons == []
    assert st["ai"]["evidence"][0]["data"] | {"tolerance": 0} == {"series": "invented-uk-homes", "claimed": 200.0, "published": 198.5,
                                                                    "unit": "thousand", "period": "2025", "tolerance": 0, "agrees": True}


def test_excerpts_licence_keeps_only_checked_statements(box):
    box.work["licence"] = "excerpts"
    common.write_json(box.ledger / "ai" / "work" / "interviews" / f"{IV}.json", box.work)
    put_interview(box, [good()])
    run(box)
    rec = common.read_json(box.ledger / "interviews" / f"{IV}.json")
    assert rec["licence"] == "excerpts" and [s["i"] for s in rec["statements"]] == [0]


# ---------------------------------------------------------------- interviews: each rule rejects

def rejected(box, statement, needle, **top):
    st, reasons = one(box, statement, **top)
    assert any(needle in r for r in reasons), reasons
    assert st is None or st["ai"] is None
    return reasons


def test_rule_scale_off_scale_verdict(box):
    rejected(box, good(verdict="lie"), "not on the scale")


def test_rule_support_verdict_without_support(box):
    rejected(box, {"i": 1, "verdict": "contradicted", "why": "Invented reasoning with nothing cited."}, "nothing to rest on")


def test_rule_direction_false_fact_check_cannot_back_supported(box):
    rejected(box, good(data=[], matches=["c_bbbbbbbbbbbb"]), "direction")


def test_rule_direction_true_fact_check_cannot_back_contradicted(box):
    rejected(box, good(verdict="contradicted", data=[], matches=["c_aaaaaaaaaaaa"]), "direction")


def test_rule_direction_mixed_ratings_back_only_mixed(box):
    rejected(box, good(data=[], matches=["c_cccccccccccc"]), "mixed")
    box2_st, reasons = one(box, good(verdict="mixed", data=[], matches=["c_aaaaaaaaaaaa", "c_bbbbbbbbbbbb"]))
    assert box2_st["ai"]["verdict"] == "mixed"


def test_rule_direction_supported_cannot_sit_on_a_figure_that_disagrees(box):
    # the speaker said 4.2; the claim is set against a period where the published figure was 4.6.
    # An official link of the model's own does not lift the rule: the code's comparison points the other way.
    rejected(box, good(data=[{"series": "invented-uk-unemployment", "claimed": 4.2, "period": "2025-10"}],
                       evidence=[{"title": "Invented release", "url": "https://www.ons.gov.uk/invented", "kind": "official"}]),
             "evidence points the other way")


def test_rule_direction_holds_whatever_else_is_cited(box):
    own = [{"title": "Invented release", "url": "https://www.ons.gov.uk/invented", "kind": "official"}]
    rejected(box, good(verdict="contradicted", data=[], matches=["c_aaaaaaaaaaaa"], evidence=own), "evidence points the other way")   # a True fact-check
    rejected(box, good(verdict="contradicted", evidence=own), "evidence points the other way")                                       # a figure that agrees
    rejected(box, good(data=[], matches=["c_bbbbbbbbbbbb"], evidence=own), "evidence points the other way")                          # a False fact-check
    st, reasons = one(box, good(verdict="mixed", data=[], matches=["c_aaaaaaaaaaaa"], evidence=own))
    assert st["ai"]["verdict"] == "mixed"                                                                                            # mixed can stand


def test_rule_support_a_candidate_cited_as_a_link_is_treated_as_a_match(box):
    false_url = "https://checker.invented.example/c_bbbbbbbbbbbb"
    reasons = rejected(box, good(data=[], evidence=[{"title": "Fact-check", "url": false_url, "kind": "fact-check"}]), "evidence points the other way")
    assert "false" in reasons[0]
    st, _ = one(box, good(verdict="contradicted", data=[], why="An invented fact-check of the same claim rated it False.",
                          evidence=[{"title": "Fact-check", "url": false_url, "kind": "fact-check"}]))
    assert [m["claim_id"] for m in st["matches"]] == ["c_bbbbbbbbbbbb"] and st["ai"]["verdict"] == "contradicted"


def test_rule_support_the_interview_itself_is_never_evidence(box):
    itself = [{"title": "The interview itself", "url": "https://www.gov.uk/government/speeches/invented", "kind": "earlier-statement"}]
    rejected(box, good(verdict="contradicted", data=[], evidence=itself), "the interview itself cannot be cited")
    rejected(box, good(evidence=itself), "the interview itself cannot be cited")


def test_rule_support_a_link_the_work_file_supplied_does_not_count(box):
    page = [{"title": "The invented series page", "url": "https://statistics.invented.example/invented-uk-unemployment", "kind": "official"}]
    rejected(box, good(verdict="contradicted", data=[], evidence=page), "nothing to rest on")
    st, reasons = one(box, good(evidence=page))                           # beside a real comparison it may be listed
    assert st["ai"]["verdict"] == "supported"


def test_rule_direction_mixed_and_no_evidence(box):
    rejected(box, good(verdict="mixed", data=[], matches=["c_aaaaaaaaaaaa"]), "“mixed” cannot rest only on evidence that all points one way")
    rejected(box, good(verdict="mixed", data=[], matches=["c_bbbbbbbbbbbb"]), "“mixed” cannot rest only on evidence that all points one way")
    rejected(box, good(verdict="mixed"), "“mixed” cannot rest only on evidence that all points one way")
    rejected(box, good(verdict="no-evidence", data=[], matches=["c_aaaaaaaaaaaa"]), "“no-evidence” cannot list matched fact-checks")
    st, _ = one(box, good(verdict="mixed", data=[], matches=["c_cccccccccccc"], why="An invented fact-check rated the same claim Half True."))
    assert st["ai"]["verdict"] == "mixed"


def test_a_matched_fact_check_is_read_with_todays_rating(box):
    # the work file says True; the fact-checker has since changed it to False in the ledger
    rec = schema.claim(text="Invented claim about unemployment", speaker="Invented Speaker", rating_label="False", checker="Invented Checker",
                       url="https://checker.invented.example/c_aaaaaaaaaaaa", reviewed_on="2026-10-01", country="UK")
    rec["id"] = "c_aaaaaaaaaaaa"
    ledger_store.save_claims({rec["id"]: rec}, box.ledger)
    rejected(box, good(data=[], matches=["c_aaaaaaaaaaaa"]), "evidence points the other way")


def test_contradicted_on_a_figure_that_disagrees_is_accepted(box):
    st, reasons = one(box, good(verdict="contradicted", why="The invented office published 4.6% for October 2025, not 4.2%.",
                                data=[{"series": "invented-uk-unemployment", "claimed": 4.2, "period": "2025-10"}]))
    assert reasons == [] and st["ai"]["evidence"][0]["data"]["agrees"] is False


def test_rule_links_url_off_the_allowed_list(box):
    rejected(box, good(evidence=[{"title": "Invented blog", "url": "https://blog.invented.example/post", "kind": "official"}]), "not on the list of allowed evidence sites")


def test_rule_links_not_http_and_wrong_kind(box):
    rejected(box, good(evidence=[{"title": "Invented", "url": "ftp://www.gov.uk/x", "kind": "official"}]), "not a plainly formed http(s) link")
    rejected(box, good(evidence=[{"title": "Invented", "url": "https://www.gov.uk/x", "kind": "official-data"}]), "evidence kind")
    rejected(box, good(evidence=[{"title": "Invented", "url": "https://checker.invented.example/x", "kind": "official"}]), "is a fact-checker")
    rejected(box, good(evidence=[{"title": "Invented", "url": "https://www.gov.uk/x", "kind": ["official"]}]), "evidence kind")


@pytest.mark.parametrize("url", [
    "https://evil.invented.example\\.www.gov.uk/x",      # a browser reads the backslash as a slash and opens evil.invented.example
    "https://www.gov.uk\\@evil.invented.example/x",
    "https://www.gov.uk /x", "https://www.gov.uk/x\ty", "https://www.gov.uk/\x00",
    "https://gov.uk@evil.invented.example/", "https://www.gov.uk%2eevil.invented.example/", "https://www_gov.uk/", "https://[::1]/x"])
def test_rule_links_oddly_formed_addresses_are_refused(box, url):
    assert not ai_apply.safe_url(url)
    rejected(box, good(evidence=[{"title": "Invented", "url": url, "kind": "official"}]), "evidence link rejected")


@pytest.mark.parametrize("word", ["liar", "lying", "lied", "dishonest", "lies about", "told a lie to", "showed dishonesty to", "practised deceit on",
                                  "deceived", "deliberately misled", "LIAR", "li\u00adar", "ｌｉａｒ", "li\u200bed", "is a crook to"])
def test_rule_wording_banned_word(box, word):
    rejected(box, good(why=f"The invented figure shows the speaker {word} the public."), "banned word")
    assert common.read_jsonl(box.ledger / "ai" / "rejected.jsonl")[0]["item"] == ""          # refused wording is not kept


def test_every_model_written_string_is_screened(box):
    rejected(box, good(evidence=[{"title": "Proof the speaker lied and is a liar", "url": "https://www.ons.gov.uk/invented", "kind": "official"}]),
             "an evidence title uses the banned word")
    put_interview(box, [good()], model="Claude (the liar detector)")
    assert run(box)[0] == 1                                                               # the model's own name: the file is refused whole
    put_interview(box, [good()], summary="Invented Speaker told a lie in 1 checked statement.")
    run(box)
    assert common.read_json(box.ledger / "interviews" / f"{IV}.json")["summary"] == ""


def test_subjects_of_debate_are_not_banned_words(box):
    st, reasons = one(box, good(why="The invented figure is about benefit fraud and corruption cases, as the speaker stated: 4.2%."))
    assert reasons == [] and st["ai"]


def test_no_banned_list_means_nothing_runs(box):
    put_interview(box, [good()])
    for broken in ("banned_words: []\n", "{not yaml", None):
        if broken is None:
            (box.config / "ai.yml").unlink()
        else:
            (box.config / "ai.yml").write_text(broken)
        with pytest.raises(ai_apply.RulesError):
            ai_apply.Rules(box.config)
        assert run(box)[0] == 1
        assert not (box.ledger / "interviews").exists() and (box.ledger / "ai" / "inbox" / "interviews" / f"{IV}.json").exists()


def test_banned_words_are_whole_words_only(box):
    st, reasons = one(box, good(why="The invented figure applied to October, an earlier belief was relied on, and corruption was not mentioned."))
    assert reasons == [] and st["ai"]


def test_rule_wording_too_long(box):
    rejected(box, good(why=" ".join(["invented"] * 61)), "61 words; the limit is 60")
    rejected(box, good(why=""), "`why` is missing")


def test_rule_numbers_in_a_reason_must_be_ones_the_code_can_see(box):
    rejected(box, good(why="The rate was 9.9%, not 4.2%; 73 of 100 economists agree."), "`why`: the number “9.9” is not in the statement")
    rejected(box, good(why="Invented: 4.2% is what three hundred invented experts found."), "`why`: the number “three hundred”")
    st, _ = one(box, good(why="Published: 4.2% for October 2026, the same as the 4.2 per cent stated; within 0.15 points."))
    assert st["ai"]["verdict"] == "supported"


def test_rule_candidates_match_id_not_among_the_candidates(box):
    rejected(box, good(matches=["c_ffffffffffff"]), "not among this statement's candidates")


def test_rule_candidates_series_not_among_the_candidates(box):
    rejected(box, good(data=[{"series": "invented-uk-homes", "claimed": 4.2, "period": "2026-10"}]), "not among this statement's candidate series")


def test_rule_arithmetic_claimed_figure_must_be_in_the_statement(box):
    rejected(box, good(data=[{"series": "invented-uk-unemployment", "claimed": 3.9, "period": "2026-10"}]), "is not in the statement")


def test_rule_arithmetic_no_figure_for_the_period(box):
    rejected(box, good(data=[{"series": "invented-uk-unemployment", "claimed": 4.2, "period": "2031-01"}]), "too far back")
    rejected(box, good(data=[{"series": "invented-uk-unemployment", "claimed": 4.2, "period": "last autumn"}]), "is not YYYY")


def test_rule_stale_interview_digest(box):
    put_interview(box, [good()], digest="e" * 40)
    code, line = run(box)
    assert code == 0 and not (box.ledger / "interviews" / f"{IV}.json").exists()
    assert "transcript has changed" in common.read_jsonl(box.ledger / "ai" / "rejected.jsonl")[0]["reason"]


def test_interview_with_every_statement_rejected_is_not_published(box):
    put_interview(box, [good(verdict="nonsense")])
    run(box)
    assert not (box.ledger / "interviews" / f"{IV}.json").exists()
    kinds = [r["kind"] for r in common.read_jsonl(box.ledger / "ai" / "rejected.jsonl")]
    assert kinds == ["interview-statement", "interview"]


def test_interview_summary_with_a_wrong_count_is_left_out_but_findings_stay(box):
    put_interview(box, [good(), {"i": 1, "verdict": "bad", "why": "x"}],
                  summary="Invented Speaker made 5 checked statements and all were supported.")
    run(box)
    rec = common.read_json(box.ledger / "interviews" / f"{IV}.json")
    assert rec["summary"] == "" and rec["statements"][0]["ai"]["verdict"] == "supported"
    assert any(r["kind"] == "interview-summary" for r in common.read_jsonl(box.ledger / "ai" / "rejected.jsonl"))


def test_check_mode_writes_nothing_and_says_what_would_happen(box, capsys):
    put_interview(box, [good(), good(i=1, verdict="lie")])
    (box.ledger / "ai" / "inbox" / "summaries.json").write_text("{not json", encoding="utf-8")
    before = {f: f.read_bytes() for f in box.ledger.rglob("*") if f.is_file()}
    code, line = run(box, check=True)
    said = capsys.readouterr().out
    assert code == 0                                                       # 0 unless it crashed, malformed file or not
    assert line["interviews"] == {"published": [IV], "accepted": 1, "rejected": 1} and line["malformed"] == ["summaries.json"]
    assert f"[accepted] interview-statement {IV}#0: supported" in said and f"[refused]  interview-statement {IV}#1: verdict 'lie'" in said
    assert "[MALFORMED] summaries.json" in said and "Nothing was written (--check)" in said
    assert {f: f.read_bytes() for f in box.ledger.rglob("*") if f.is_file()} == before     # nothing written, moved or deleted


def test_malformed_inbox_file_gives_status_1_and_is_moved_aside(box):
    bad = box.ledger / "ai" / "inbox" / "summaries.json"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("{not json", encoding="utf-8")
    put_interview(box, [good()])
    code, line = run(box)
    assert code == 1 and line["malformed"] == ["summaries.json"]
    assert (box.ledger / "ai" / "inbox" / "malformed" / "summaries.json").exists() and not bad.exists()
    assert (box.ledger / "interviews" / f"{IV}.json").exists()          # the good file was still applied
    code, _ = run(box)
    assert code == 0                                                     # and the next run is not blocked


@pytest.mark.parametrize("statement", [
    good(data=[{"series": ["invented-uk-unemployment"], "claimed": 4.2, "period": "2026-10"}]),
    good(matches=[["c_aaaaaaaaaaaa"]]), good(matches={"c_aaaaaaaaaaaa": 1}), good(verdict=["supported"]), good(evidence={"url": "x"}),
    good(data=[{"series": {"a": 1}, "claimed": [4.2], "period": {"y": 2026}}]), good(why=["x"]), good(i=[0]), good(confidence="high")])
def test_odd_values_are_refused_not_crashed_on(box, statement):
    put_interview(box, [statement, {"i": 1, "verdict": "no-evidence", "why": "Nothing found settles this invented remark."}])
    code, line = run(box)
    assert code == 0 and line["interviews"] == {"published": [IV], "accepted": 1, "rejected": 1}


def test_odd_values_in_summaries_and_promises_are_refused_not_crashed_on(box):
    summary_work(box)
    common.write_json(box.ledger / "ai" / "inbox" / "summaries.json", {"model": MODEL, "items": [
        {"kind": ["person"], "id": "uk:99999", "digest": "a" * 40, "text": "Invented."}, {"kind": "person", "id": ["uk:99999"], "digest": "a" * 40, "text": "Invented."}, "x", 7]})
    put_promises(box, [{"id": ["p_1"], "status": "kept"}, {"id": {"a": 1}}, 5], new=[new_item(topic=["Health"]), new_item(title=["x"]), "y"])
    code, line = run(box)
    assert code == 0 and line["summaries"]["rejected"] == 4 and line["promises"]["rejected"] == 3
    assert line["new_promises"] == {"accepted": 1, "rejected": 2}                           # a list for a topic is just no topic


def test_a_crash_on_one_file_is_treated_as_malformed_and_the_rest_is_applied(box, monkeypatch):
    summary_work(box)
    put_summary(box, "Invented Checker has rated 3 statements by Invented Person.")
    put_interview(box, [good()])
    monkeypatch.setattr(ai_apply, "allowed_numbers", lambda item: 1 / 0)
    code, line = run(box)
    assert code == 1 and line["malformed"] == ["summaries.json"] and line["interviews"]["accepted"] == 1
    assert (box.ledger / "ai" / "inbox" / "malformed" / "summaries.json").exists()
    assert "ZeroDivisionError" in common.read_jsonl(box.ledger / "ai" / "rejected.jsonl")[-1]["reason"]
    monkeypatch.undo()
    assert ai_apply.apply(box.ledger, box.config)[0] == 0                                    # tomorrow's run is not blocked


def test_inbox_file_without_a_model_name_is_malformed(box):
    common.write_json(box.ledger / "ai" / "inbox" / "interviews" / f"{IV}.json", {"id": IV, "statements": []})
    assert run(box)[0] == 1


def test_empty_inbox_does_nothing(box):
    code, _ = run(box)
    assert code == 0 and not (box.ledger / "ai" / "runs.jsonl").exists()


# ---------------------------------------------------------------- summaries

def summary_work(box):
    item = {"kind": "person", "id": "uk:99999", "name": "Invented Person", "digest": "a" * 40, "basis": {"claims": 3, "promises": 1},
            "counts": {"claims": {"by_rating": {"false": 2, "true": 1}, "by_label": {"False": 1, "Pants on Fire": 1, "True": 1},
                                  "by_checker": {"Invented Checker": 3}, "by_year": {"2024": 1, "2026": 2}},
                       "promises": {"by_status": {"kept": 1}, "by_label": {"Promise Kept": 1}, "by_tracker": {"Invented Tracker": 1}}},
            "claims": [{"date": "2026-03-05", "text": "Invented claim that 40,000 nurses were hired", "rating": "false", "rating_label": "False", "checker": "Invented Checker", "url": "https://checker.invented.example/1"},
                       {"date": "2026-01-10", "text": "Invented claim about hospital waiting lists", "rating": "false", "rating_label": "Pants on Fire", "checker": "Invented Checker", "url": "https://checker.invented.example/2"},
                       {"date": "2024-06-01", "text": "Invented claim about schools", "rating": "true", "rating_label": "True", "checker": "Invented Checker", "url": "https://checker.invented.example/3"}],
            "promises": [{"title": "Invented promise to build 5 hospitals", "status": "kept", "status_label": "Promise Kept", "tracker": "Invented Tracker", "url": "https://tracker.invented.example/1", "made_on": "2024-06-13"}]}
    common.write_json(box.ledger / "ai" / "work" / "summaries.json", {"items": [item]})
    return item


def put_summary(box, text, digest="a" * 40, ident="uk:99999"):
    common.write_json(box.ledger / "ai" / "inbox" / "summaries.json",
                      {"model": MODEL, "items": [{"kind": "person", "id": ident, "digest": digest, "text": text}]})


def summary_result(box):
    run(box)
    stored = (common.read_json(box.ledger / "ai" / "summaries.json") or {}).get("people", {}).get("uk:99999")
    return stored, [r["reason"] for r in common.read_jsonl(box.ledger / "ai" / "rejected.jsonl")]


def test_good_summary_is_stored_with_basis_digest_and_stamp(box):
    summary_work(box)
    put_summary(box, "Invented Checker has rated 3 statements by Invented Person between 2024 and 2026: 2 were rated False or Pants on Fire "
                     "and 1 True. One concerned a claim that 40,000 nurses were hired. Invented Tracker rates 1 promise, to build 5 hospitals, as Promise Kept. "
                     "In all there are 4 records, the first dated June 2024.")
    stored, reasons = summary_result(box)
    assert reasons == []
    assert stored["basis"] == {"claims": 3, "promises": 1} and stored["digest"] == "a" * 40
    assert (stored["model"], stored["run"], stored["reviewed"]) == (MODEL, "2026-12-24", False)
    assert set(common.read_json(box.ledger / "ai" / "summaries.json")) == {"people", "places", "governments"}


def test_rule_numbers_number_not_in_the_records(box):
    summary_work(box)
    put_summary(box, "Invented Checker has rated 3 statements by Invented Person, and 67% of them were rated False.")
    stored, reasons = summary_result(box)
    assert stored is None and "“67” is not a count of the records" in reasons[0]


def test_rule_numbers_days_and_months_of_dates_are_not_counts(box):
    # records: dated 5 March, 10 January and 1 June. "5", "10" and "6" must not become available as counts.
    summary_work(box)
    put_summary(box, "Invented Checker rated 10 of this person's claims False and 5 True across 6 checks.")
    stored, reasons = summary_result(box)
    assert stored is None and "“10” is not a count of the records" in reasons[0]


def test_rule_numbers_a_quotation_must_be_three_words_and_match_whole_words(box):
    item = summary_work(box)
    item["claims"][2]["text"] = "Invented claim about schools built since 1945"
    common.write_json(box.ledger / "ai" / "work" / "summaries.json", {"items": [item]})
    put_summary(box, 'Invented Checker rated this person False on "45%" of 3 checks.')
    assert "“45”" in summary_result(box)[1][-1]
    put_summary(box, 'Invented Checker rated 3 statements, one about "schools built since 194".')
    assert "“194”" in summary_result(box)[1][-1]


def test_rule_numbers_spelled_out_number_is_checked_too(box):
    summary_work(box)
    put_summary(box, "Invented Checker has rated seven statements by Invented Person.")
    assert "“seven”" in summary_result(box)[1][0]


def test_numbers_inside_a_quotation_from_the_records_and_ordinals_are_ignored(box):
    item = summary_work(box)
    item["claims"][1]["text"] = "Invented claim that waiting lists fell by 12% in COVID-19 wards"
    common.write_json(box.ledger / "ai" / "work" / "summaries.json", {"items": [item]})
    put_summary(box, "The 2nd of 3 fact-checks concerned the statement “waiting lists fell by 12% in COVID-19 wards”.")
    stored, reasons = summary_result(box)
    assert reasons == [] and stored


def test_rule_stale_summary_digest(box):
    summary_work(box)
    put_summary(box, "Invented Checker has rated 3 statements.", digest="b" * 40)
    stored, reasons = summary_result(box)
    assert stored is None and reasons[0].startswith("stale")


def test_summary_for_an_item_not_in_the_work_file_banned_word_and_length(box):
    summary_work(box)
    put_summary(box, "Invented text.", ident="uk:00000")
    assert "not an item in the current work file" in summary_result(box)[1][-1]
    put_summary(box, "Invented Person is dishonest.")
    assert "banned word" in summary_result(box)[1][-1]
    put_summary(box, " ".join(["invented"] * 91))
    assert "91 words; the limit is 90" in summary_result(box)[1][-1]


def test_allowed_numbers_follow_the_three_part_rule():
    item = {"basis": {"claims": 12, "promises": 2}, "name": "Invented 2019 to 2024",
            "claims": [{"date": "2023-05-17", "text": "Invented claim of £1.5bn and 40,000 nurses", "rating_label": "False", "checker": "A", "rating": "false"},
                       {"date": "2023-06-01", "text": "Invented", "rating_label": "False", "checker": "B", "rating": "false"},
                       {"date": "2022-06-01", "text": "Invented", "rating_label": "True", "checker": "B", "rating": "true"}],
            "promises": [{"title": "Invented promise of 300 officers", "status": "kept", "status_label": "Kept", "tracker": "T", "made_on": "2021-01-02"}]}
    allowed = ai_apply.allowed_numbers(item)
    assert {12, 2, 14} <= allowed                      # (a) basis counts and their sum
    assert {1, 3} <= allowed                           # (a) per checker (A 1, B 2), per label, and sums of those
    assert {2023, 2022, 2021} <= allowed               # (b) the years of dates in the records...
    assert 17 not in allowed and 5 not in allowed and 6 not in allowed      # ...but not their days or months
    assert {1.5e9, 40000, 300, 2019, 2024} <= allowed  # (c) figures in the text, title and name
    assert 7 not in allowed and 1.5 not in allowed and 67 not in allowed
    # with counts made by code, the years they are split by count too, whether or not a record of that year is listed
    item["counts"] = {"claims": {"by_year": {"2017": 9, "2023": 3}}, "promises": {"by_year": {"2016": 2}}}
    assert {2017, 2016, 9, 3, 12} <= ai_apply.allowed_numbers(item) and 2018 not in ai_apply.allowed_numbers(item)


# ---------------------------------------------------------------- promises

def register_promise(box, uid="invented-one", label=""):
    rec = schema.promise(title="Invented promise one", made_by="Invented Party", status_label=label, tracker=ai_apply.REGISTER, url=DOC,
                         quote="Invented quote: we will recruit 6,500 new teachers.", country="UK", gov="uk-invented", via="register",
                         source_made=DOC, uid=uid, tracker_url="https://tracker.invented.example/p1")
    ledger_store.upsert_promises([rec], via="register", root=box.ledger, complete=False)
    return rec


def pair_for(box, rec, **over):
    """The promise named a number: unemployment at or below 4.0% by 31 October 2026. The stored figure for October is 4.2%."""
    pair = {"id": rec["id"], "target_value": 4.0, "target_unit": "%", "target_direction": "at_or_below", "deadline": "2026-10-31",
            "baseline_date": "2025-10-01", "series_key": "invented-uk-unemployment", **over}
    common.write_json(box.ledger / "pairs.json", {"pairs": [pair]})


def digest_of(box, rec):
    import ai_queue
    return next(w for w in ai_queue.promise_items(box.ledger) if w["id"] == rec["id"])["digest"]


def put_promises(box, items=(), new=()):
    common.write_json(box.ledger / "ai" / "inbox" / "promises.json", {"model": MODEL, "items": list(items), "new": list(new)})


def reasons_of(box):
    return [r["reason"] for r in common.read_jsonl(box.ledger / "ai" / "rejected.jsonl")]


def assess(box, rec, **item):
    before = len(reasons_of(box))
    put_promises(box, [{"id": rec["id"], "digest": digest_of(box, rec), **item}])
    run(box)
    stored = (common.read_json(box.ledger / "ai" / "promise_assessments.json") or {}).get(rec["id"])
    new = reasons_of(box)[before:]
    return (None if new else stored), (new or [""])[-1]


LINK = [{"title": "Invented statute", "url": "https://www.legislation.gov.uk/invented", "kind": "official"}]


def test_promise_assessment_is_stored_beside_the_promise_never_over_it(box):
    rec = register_promise(box)
    pair_for(box, rec)
    a, why = assess(box, rec, status="broken", why="The invented rate at the deadline was 4.2%, above the 4.0% target.", evidence=[])
    assert why == ""
    assert (a["status"], a["model"], a["run"], a["reviewed"], a["digest"]) == ("broken", MODEL, "2026-12-24", False, digest_of(box, rec))
    assert a["evidence"] == [{"title": "Invented invented-uk-unemployment", "url": "https://statistics.invented.example/invented-uk-unemployment", "kind": "official",
                              "opened": ""}]                                       # no network in the tests, so no page was read
    stored = ledger_store.load_promises(box.ledger)[rec["id"]]
    assert stored["status"] == "not-rated" and stored["status_label"] == ""      # the promise record itself is untouched
    hist = [h for h in common.read_jsonl(box.ledger / "promise_history.jsonl") if h["kind"] == "ai-assessment"]
    assert hist == [{"id": rec["id"], "date": "2026-12-24", "status": "broken", "status_label": "AI-assessed",
                     "title": "The invented rate at the deadline was 4.2%, above the 4.0% target.", "url": "", "kind": "ai-assessment"}]


def test_paired_promise_kept_or_broken_only_as_the_stored_figures_say(box):
    rec = register_promise(box)
    pair_for(box, rec)                                                  # target 4.0 or below; October's figure is 4.2: missed
    a, why = assess(box, rec, status="kept", why="Invented: the target was met.", evidence=LINK)
    assert a is None and "“kept”, but the stored figure ['2026-10', 4.2] misses the target of 4.0" in why
    pair_for(box, rec, target_value=4.5)                                # now met
    a, why = assess(box, rec, status="broken", why="Invented: the target was missed.")
    assert a is None and "“broken”, but the stored figure ['2026-10', 4.2] meets the target of 4.5" in why
    a, why = assess(box, rec, status="kept", why="The invented rate was 4.2% at the deadline, under the 4.5% target.")
    assert a["status"] == "kept"


def test_paired_promise_before_its_deadline_and_baseline_targets(box):
    rec = register_promise(box)
    pair_for(box, rec, deadline="2027-06-30")                           # not yet due: the figures cannot settle it
    for status in ("kept", "broken"):
        a, why = assess(box, rec, status=status, why="Invented reasoning with no link.")
        assert a is None and "before the stored figures can settle it" in why
    a, why = assess(box, rec, status="in-progress", why="The invented rate has moved from 4.6% to 4.4% against a target of 4.0%.")
    assert a["status"] == "in-progress"                                 # the stored comparison is enough for that
    # "lower than when we came in": the target is the series' own figure on the baseline date (4.6)
    pair_for(box, rec, target_value=None, target_from="baseline")
    a, why = assess(box, rec, status="broken", why="Invented: it rose.")
    assert a is None and "meets the target of 4.6" in why


def test_promise_own_document_and_supplied_links_are_not_evidence(box):
    rec = register_promise(box)                                         # no pair
    own_doc = [{"title": "The invented programme", "url": DOC, "kind": "official"}]
    a, why = assess(box, rec, status="broken", why="Invented reasoning.", evidence=own_doc)
    assert a is None and "the document the promise was made in cannot be cited" in why
    tracker = [{"title": "Invented tracker page", "url": "https://tracker.invented.example/p1", "kind": "official"}]
    a, why = assess(box, rec, status="stalled", why="Invented reasoning.", evidence=tracker)
    assert a is None and "with no evidence" in why
    a, why = assess(box, rec, status="stalled", why="Invented reasoning.", evidence=LINK)
    assert a["status"] == "stalled"


def test_promise_history_line_only_when_the_ai_status_moves(box, monkeypatch):
    rec = register_promise(box)
    assess(box, rec, status="in-progress", why="Invented: action is under way.", evidence=LINK)
    monkeypatch.setattr(common, "today", lambda: "2026-12-25")
    assess(box, rec, status="in-progress", why="Invented: action is under way.", evidence=LINK)     # same status again: no new line
    assess(box, rec, status="kept", why="Invented: the outcome happened.", evidence=LINK)
    hist = common.read_jsonl(box.ledger / "promise_history.jsonl")
    assert [(h["date"], h["status"]) for h in hist if h["kind"] == "ai-assessment"] == [("2026-12-24", "in-progress"), ("2026-12-25", "kept")]
    assert hist == sorted(hist, key=lambda h: (h["id"], h.get("date", ""), h.get("kind", "")))


def test_promise_rules_scale_stale_support_links_wording_numbers(box):
    rec = register_promise(box)
    base = {"status": "kept", "why": "Invented reasoning.", "evidence": LINK}
    cases = [({"status": "abandoned"}, "not on the scale"), ({"digest": "x"}, "stale"), ({"evidence": []}, "with no evidence"),
             ({"evidence": [{"title": "Invented", "url": "https://blog.invented.example/", "kind": "official"}]}, "not on the list of allowed evidence sites"),
             ({"why": "Invented: the minister lied."}, "banned word"), ({"id": "p_000000000000"}, "not a promise in the ledger's own register"),
             ({"why": "Invented: 9,999 teachers were recruited."}, "`why`: the number “9,999” is not in the promise"),
             ({"status": ["kept"]}, "not on the scale")]
    for change, needle in cases:
        put_promises(box, [{"id": rec["id"], "digest": digest_of(box, rec), **base, **change}])
        run(box)
        assert needle in reasons_of(box)[-1], (change, reasons_of(box)[-1])
    assert not (box.ledger / "ai" / "promise_assessments.json").exists()
    full = {"id": rec["id"], "digest": digest_of(box, rec), **base}
    put_promises(box, [{**full, "status": "not-rated", "evidence": []}, full])
    run(box)
    assert "listed twice" in reasons_of(box)[-1]
    assert common.read_json(box.ledger / "ai" / "promise_assessments.json")[rec["id"]]["status"] == "not-rated"


# ---------------------------------------------------------------- promises the AI pass proposes (finding 4)

def new_item(**over):
    base = {"title": "Recruit invented teachers", "quote": "Invented pledge: we will recruit 500 more invented teachers by 2028.",
            "made_by": "Somebody Entirely Different", "made_on": "1999-01-01", "gov": "us-invented", "country": "US", "source_made": DOC,
            "topic": "Health", "where": "page 12"}
    base.update(over)
    return base


def test_new_promise_is_accepted_only_with_its_quote_found_and_takes_its_maker_from_the_list(box):
    put_promises(box, new=[new_item()])
    code, line = run(box)
    assert code == 0 and line["new_promises"] == {"accepted": 1, "rejected": 0}
    (rec,) = ledger_store.load_promises(box.ledger).values()
    assert rec["tracker"] == "Promise ledger register" and rec["url"] == rec["source_made"] == DOC
    assert rec["status"] == "not-rated" and rec["status_label"] == "" and rec["via"] == "ai-pass"
    # who, which government, which country, which party and when: from documents.yml, whatever the model sent
    assert (rec["made_by"], rec["gov"], rec["country"], rec["party"], rec["made_on"]) == ("Invented Party", "uk-invented", "UK", "Lab", "2024-06-13")
    assert rec["said_in"] == "Invented programme 2024, page 12" and rec["topic"] == "Health"
    added = rec["added_by"]
    assert (added["model"], added["run"], added["reviewed"], added["quote_checked"], added["checked_on"]) == (MODEL, "2026-12-24", False, True, "2026-12-24")
    assert len(added["document_sha1"]) == 40 and "Invented filler" not in str(rec)          # a fingerprint, not the document
    assert rec["id"] == common.make_id("p", DOC, "recruit-invented-teachers") and schema.check_promise(rec) == []
    assert [h["kind"] for h in common.read_jsonl(box.ledger / "promise_history.jsonl")] == ["first-seen"]


def test_rule_documents_new_promise_from_an_unlisted_document(box):
    put_promises(box, new=[new_item(source_made="https://documents.invented.example/unlisted")])
    run(box)
    assert "is not the address of a document in config/documents.yml" in reasons_of(box)[0]
    assert ledger_store.load_promises(box.ledger) == {}


def test_new_promise_other_rules(box):
    register_promise(box)
    cases = [(new_item(quote="We will abolish the invented tax in our first year."), "the quote is not in the document"),
             (new_item(quote="Too short"), "must be 12 to 400"),
             (new_item(quote="Invented " * 60), "must be 12 to 400"),
             (new_item(quote="invented  QUOTE: we will recruit 6,500 new teachers."), "same quote is already in the ledger"),
             (new_item(title="Invented title " * 6), "must be 1 to 60"),
             (new_item(title="Stop the invented liars"), "uses the banned word"),
             (new_item(where="the page where they lied"), "uses the banned word")]
    for item, needle in cases:
        put_promises(box, new=[item])
        run(box)
        assert needle in reasons_of(box)[-1], (needle, reasons_of(box)[-1])
    assert len(ledger_store.load_promises(box.ledger)) == 1
    put_promises(box, new=[new_item(), new_item(title="Recruit invented teachers again")])     # the same quote twice in one batch
    run(box)
    assert "same quote is already in the ledger" in reasons_of(box)[-1] and len(ledger_store.load_promises(box.ledger)) == 2


DOCUMENT = ("We will not raise the invented tax on working people, and we will protect the invented health service "
            "and abolish invented waiting lists for good. " + "Invented padding. " * 120 + "We will plant one million invented trees in every invented county.")


@pytest.mark.parametrize("quote,why", [
    ("we will protect the invented health service", ""),
    ("We will not raise the   invented tax on working people", ""),                                      # spacing and case aside
    ("We will not raise the invented tax … and abolish invented waiting lists for good", ""),              # trimmed, in order, close together
    ("We will not raise the invented tax [...] abolish invented waiting lists for good.", ""),
    ("We will … abolish … the invented health service", "under 5 words"),                                 # stitched from scraps
    ("abolish invented waiting lists for good … We will not raise the invented tax", "not found in the document in this order"),
    ("We will not raise the invented tax … We will plant one million invented trees", "not found in the document in this order within 1,500"),
    ("We will raise the invented tax on working people", "the quote is not in the document"),
    ("…", "the quote is empty"),
])
def test_quote_check(quote, why):
    problem = ai_apply.quote_problem(quote, DOCUMENT)
    assert (problem == "") if not why else (why in problem), problem


def test_curly_and_straight_quotation_marks_are_the_same_words():
    assert ai_apply.quote_problem("we’ll end the “invented” levy - for good", "Invented: we'll end the \"invented\" levy – for good.") == ""


def test_new_promise_limit_per_run(box):
    ai = yaml.safe_load((box.config / "ai.yml").read_text())
    ai["limits"]["new_promises"] = 2
    (box.config / "ai.yml").write_text(yaml.safe_dump(ai))
    put_promises(box, new=[new_item(title=f"Invented pledge {n}", quote=f"Invented pledge number {n}: we will do invented thing {n}.") for n in range(4)])
    _, line = run(box)
    assert line["new_promises"] == {"accepted": 2, "rejected": 2} and "over the limit of 2" in reasons_of(box)[-1]


class Page:
    """A stand-in for the polite HTTP client: hands back one page, or fails."""

    def __init__(self, body=None, content_type="text/html", fail=None):
        self.body, self.type, self.fail, self.calls = body, content_type, fail, []

    def get(self, url, **kw):
        self.calls.append(url)
        if self.fail:
            raise self.fail
        body, ctype = self.body, self.type

        class R:
            content = body if isinstance(body, bytes) else (body or "").encode()
            text = "" if isinstance(body, bytes) else body
            headers = {"Content-Type": ctype}
        return R()


def no_local_copy(box):
    (box.config / "documents.yml").write_text(yaml.safe_dump([{"url": DOC, "country": "UK", "gov": "uk-invented", "title": "Invented programme 2024",
                                                               "made_by": "Invented Party", "date": "2024-06-13"}]))


def test_document_is_fetched_when_applied_and_only_cached_outside_git(box):
    no_local_copy(box)
    page = Page(f"<html><body><nav>Invented menu</nav><main><p>{DOC_TEXT}</p></main></body></html>")
    put_promises(box, new=[new_item(), new_item(title="Invented other", quote="Invented pledge: we will abolish invented homework.")])
    _, line = run(box, http=page)
    assert line["new_promises"] == {"accepted": 1, "rejected": 1} and "the quote is not in the document" in reasons_of(box)[-1]
    assert page.calls == [DOC]                                                               # read once for both proposals
    cached = list((box.ledger.parent / "pipeline" / "cache" / "documents").glob("*.txt"))
    assert len(cached) == 1 and not list(box.ledger.rglob("*.txt"))                          # pipeline/cache/ is git-ignored; the ledger holds no copy
    assert "pipeline/cache/" in (Path(__file__).resolve().parent.parent / ".gitignore").read_text()


def test_document_that_cannot_be_read_refuses_the_proposal_so_it_can_be_made_again(box):
    no_local_copy(box)
    for page in (Page(fail=common.Blocked("robots.txt disallows it")), Page(fail=OSError("no network")), Page("<html><body>Too short</body></html>"),
                 Page(b"%PDF-1.7 not really a pdf", "application/pdf")):
        put_promises(box, new=[new_item()])
        code, line = run(box, http=page)
        assert code == 0 and line["new_promises"] == {"accepted": 0, "rejected": 1}
        assert "document could not be read on this run" in reasons_of(box)[-1]
    assert ledger_store.load_promises(box.ledger) == {}


def test_dry_run_without_the_network_says_it_will_be_checked_later(box, capsys):
    no_local_copy(box)
    put_promises(box, new=[new_item(), new_item(title="x" * 61)])
    code, line = run(box, check=True, http=Page(fail=OSError("no network")))
    said = capsys.readouterr().out
    assert code == 0 and line["new_promises"] == {"accepted": 0, "rejected": 1}              # the over-long title is still refused
    assert "[pending]  new-promise Recruit invented teachers" in said and "will be checked when published" in said
    assert not (box.ledger.parent / "pipeline").exists()                                     # a dry run caches nothing either


def test_a_document_entry_must_say_who_made_it(box):
    (box.config / "documents.yml").write_text(yaml.safe_dump([{"url": DOC, "country": "UK", "gov": "uk-invented", "text": "invented-programme.txt"}]))
    put_promises(box, new=[new_item()])
    run(box)
    assert "does not give this document a `made_by`" in reasons_of(box)[-1]


# ---------------------------------------------------------------- candidates that documents.py offered

SECOND = "https://documents.invented.example/speech-2025"
TREES = "Invented closing pledge: we will plant one million invented trees in every invented county."


def offer(box, *quotes, url=DOC, where="page 7 of the PDF"):
    """The work file documents.py would have written, and the ids of its candidates."""
    ids = [common.make_id("d", url, q) for q in quotes]
    common.write_json(box.ledger / "ai" / "work" / "documents.json", {"documents": [
        {"url": url, "title": "Invented programme 2024", "candidates": [{"id": i, "quote": q, "where": where} for i, q in zip(ids, quotes)]}]})
    return ids


def put_box(box, **top):
    common.write_json(box.ledger / "ai" / "inbox" / "promises.json", {"model": MODEL, "items": [], "new": [], **top})


def test_a_candidate_brings_its_own_quote_document_and_place(box):
    quote = "Invented pledge: we will recruit 500 more invented teachers by 2028."
    (cid,) = offer(box, quote)
    put_box(box, new=[{"candidate": cid, "title": "Recruit 500 more invented teachers", "topic": "Health", "quote": "something else", "source_made": "https://elsewhere.invented.example/"}])
    code, line = run(box)
    assert code == 0 and line["new_promises"] == {"accepted": 1, "rejected": 0}
    (rec,) = ledger_store.load_promises(box.ledger).values()
    assert (rec["quote"], rec["source_made"], rec["said_in"]) == (quote, DOC, "Invented programme 2024, page 7 of the PDF")
    assert rec["made_by"] == "Invented Party" and rec["added_by"]["quote_checked"] is True and rec["topic"] == "Health"


def test_a_candidates_quote_is_still_looked_for_in_the_document(box):
    (cid,) = offer(box, "Invented pledge: we will abolish invented homework.")            # the document has changed since it was offered
    put_box(box, new=[{"candidate": cid, "title": "Abolish invented homework"}])
    run(box)
    assert reasons_of(box) == ["the quote is not in the document"]


def test_a_candidate_the_work_file_does_not_hold(box):
    quote = "Invented pledge: we will recruit 500 more invented teachers by 2028."
    gone, _ = common.make_id("d", DOC, quote), offer(box, TREES)
    put_box(box, new=[{"candidate": gone, "title": "One"}, {"candidate": "d_nonsense", "title": "Two"}, {"candidate": ["d"], "title": "Three"}])
    run(box)
    first, second, third = reasons_of(box)
    assert "is not in the current work file" in first and "is not a candidate id" in second and "is not a candidate id" in third
    # with the words it was made from beside it, it stands on its own
    put_box(box, new=[{"candidate": gone, "title": "Recruit invented teachers", "quote": quote, "source_made": DOC}])
    assert run(box)[1]["new_promises"]["accepted"] == 1
    # an id whose words were changed by hand in the work file is refused
    path = box.ledger / "ai" / "work" / "documents.json"
    path.write_text(path.read_text().replace("one million", "nine million"))
    put_box(box, new=[{"candidate": common.make_id("d", DOC, TREES), "title": "Plant invented trees"}])
    run(box)
    assert "are not the ones its id was made from" in reasons_of(box)[-1]


def test_considered_ids_are_kept_as_id_and_date_only_and_once(box, capsys):
    a, b, c = offer(box, TREES, "Invented pledge number 1: we will do invented thing 1.", "Invented pledge number 2: we will do invented thing 2.")
    put_box(box, considered=[a, b, a, "p_000000000000", 7, c], new=[{"candidate": c, "title": "Do invented thing 2"}])
    code, line = run(box)
    assert code == 0 and line["considered"] == {"accepted": 2, "rejected": 2} and line["new_promises"]["accepted"] == 1
    path = box.ledger / "ai" / "considered.jsonl"
    assert common.read_jsonl(path) == [{"id": a, "date": "2026-12-24"}, {"id": b, "date": "2026-12-24"}]      # c was proposed, so it is judged as a proposal
    put_box(box, considered=[a])
    assert run(box)[1]["considered"] == {"accepted": 0, "rejected": 0} and len(common.read_jsonl(path)) == 2
    put_box(box, considered="d_0123456789ab")
    assert run(box)[0] == 0 and "`considered` is not a list" in reasons_of(box)[-1]


def test_the_same_words_from_two_documents_of_one_government_are_held_once(box):
    docs = yaml.safe_load((box.config / "documents.yml").read_text())
    other = {"url": "https://documents.invented.example/us", "country": "US", "gov": "us-invented", "title": "Invented platform", "made_by": "Invented US Party", "date": "2024-07-08",
             "text": "invented-programme.txt"}
    (box.config / "documents.yml").write_text(yaml.safe_dump(docs + [{**docs[0], "url": SECOND, "title": "Invented speech 2025", "date": "2025-01-05"}, other]))
    put_box(box, new=[new_item(), new_item(source_made=SECOND, title="Recruit invented teachers, again", quote="Invented pledge - we will recruit 500 more invented teachers by 2028"),
                      new_item(source_made=other["url"])])
    _, line = run(box)
    assert line["new_promises"] == {"accepted": 2, "rejected": 1} and "same quote is already in the ledger for this government or place" in reasons_of(box)[-1]
    assert {p["gov"] for p in ledger_store.load_promises(box.ledger).values()} == {"uk-invented", "us-invented"}      # another government may promise the same


def test_a_deadline_is_kept_only_when_the_quote_gives_it(box):
    put_box(box, new=[new_item(deadline="2028-12-31", deadline_note="end of 2028"),
                      new_item(title="Plant invented trees", quote=TREES, deadline="2030-12-31", deadline_note="end of 2030"),
                      new_item(title="Protect the invented health service", quote="we will protect the invented health service", deadline_note="end of the term")])
    _, line = run(box)
    assert line["new_promises"] == {"accepted": 3, "rejected": 0}
    got = {p["title"]: (p["deadline"], p["deadline_note"]) for p in ledger_store.load_promises(box.ledger).values()}
    assert got == {"Recruit invented teachers": ("2028-12-31", "end of 2028"), "Plant invented trees": ("", ""), "Protect the invented health service": ("", "end of the term")}
    (row,) = common.read_jsonl(box.ledger / "ai" / "rejected.jsonl")                         # the promise stays, and what was dropped is on the record
    assert row["kind"] == "new-promise-deadline" and "deadline 2030-12-31 dropped: its year is not in the quote" in row["reason"] and row["item"] == ""


def test_the_title_and_the_deadline_note_are_screened_like_everything_else(box):
    cases = [({"deadline_note": "x" * 81}, "is 81 characters; it must be at most 80"), ({"deadline_note": "when the liars go"}, "banned word"),
             ({"deadline_note": ["2028"]}, "`deadline_note` is not text"), ({"deadline_note": "by 2031"}, "`deadline_note`: the number “2031” is not in the quote"),
             ({"title": "Recruit 600 invented teachers"}, "the title: the number “600” is not in the quote"),
             ({"title": "Recruit teachers by 2031", "deadline": "2031-12-31"}, "the title: the number “2031” is not in the quote")]
    for change, needle in cases:
        put_box(box, new=[new_item(**change)])
        run(box)
        assert needle in reasons_of(box)[-1], (change, reasons_of(box)[-1])
    assert ledger_store.load_promises(box.ledger) == {}


def test_a_states_promise_belongs_to_its_place_and_to_no_national_government(box):
    state = {"url": "https://governor.invented.example/address", "country": "US", "level": "state", "area": "TX", "office": "Governor of Texas", "title": "Invented address",
             "made_by": "Pat Example", "party": "R", "date": "2026-02", "licence": "open", "text": "invented-programme.txt"}
    (box.config / "documents.yml").write_text(yaml.safe_dump([state, {**state, "url": "https://nowhere.invented.example/", "area": "Texas"}]))
    put_box(box, new=[new_item(source_made=state["url"]), new_item(source_made="https://nowhere.invented.example/")])
    run(box)
    (rec,) = ledger_store.load_promises(box.ledger).values()
    assert (rec["gov"], rec["level"], rec["area"], rec["country"], rec["party"]) == ("", "state", "TX", "US", "R")
    assert (rec["government"], rec["made_by"], rec["made_on"]) == ("Governor of Texas, Pat Example", "Pat Example", "2026-02-01")
    assert rec["date_note"].startswith("only the month is known, February 2026") and schema.check_promise(rec) == []
    assert "or a `level`, an `area` and an `office`" in reasons_of(box)[-1]
    import ai_queue
    (item,) = ai_queue.promise_items(box.ledger, box.config)
    assert (item["gov"], item["level"], item["area"], item["government"]) == ("", "state", "TX", "Governor of Texas, Pat Example")
    assert audit(box) == 0


def test_limits_can_be_raised_for_one_run(box, monkeypatch):
    many = [new_item(title=f"Invented pledge {n}", quote=f"Invented pledge number {n}: we will do invented thing {n}.") for n in range(4)]
    ai = yaml.safe_load((box.config / "ai.yml").read_text())
    ai["limits"]["new_promises"] = 1
    (box.config / "ai.yml").write_text(yaml.safe_dump(ai))
    monkeypatch.setenv("PL_AI_LIMITS", "new_promises=3, promises=400, nonsense, summaries=x")
    put_promises(box, new=many)
    assert run(box)[1]["new_promises"] == {"accepted": 3, "rejected": 1}


def test_the_dry_run_counts_what_waits_against_the_limit(box, capsys):
    ai = yaml.safe_load((box.config / "ai.yml").read_text())
    ai["limits"]["new_promises"] = 2
    (box.config / "ai.yml").write_text(yaml.safe_dump(ai))
    no_local_copy(box)
    put_promises(box, new=[new_item(title=f"Invented pledge {n}", quote=f"Invented pledge number {n}: we will do invented thing {n}.") for n in range(4)])
    _, line = run(box, check=True, http=Page(fail=OSError("no network")))
    said = capsys.readouterr().out
    assert said.count("[pending]") == 2 and said.count("over the limit of 2 new promises in one run") == 2 and line["new_promises"]["rejected"] == 2


# ---------------------------------------------------------------- evidence links are opened by code

class Web:
    """The polite client with invented pages behind it: {address: (status, page) or an error}."""

    def __init__(self, **pages):
        self.pages, self.asked = {"https://www.legislation.gov.uk/" + k: v for k, v in pages.items()}, []

    def look(self, url):
        self.asked.append(url)
        got = self.pages.get(url, (404, b""))
        if isinstance(got, Exception):
            raise got
        status, body, *final = got
        return common.Look(status, final[0] if final else url, "application/pdf" if body[:5] == b"%PDF-" else "text/html", body, False)


def a_page(text):
    return (200, f"<html><head><title>Invented</title></head><body><main><p>{text}</p><p>{'Invented filler sentence. ' * 80}</p></main></body></html>".encode())


def law(page):
    return [{"title": "Invented statute", "url": "https://www.legislation.gov.uk/" + page, "kind": "official"}]


def open_and_assess(box, rec, web, page="act", why="Invented: 6,512 teachers were recruited.", check=False, online=None):
    before = len(reasons_of(box))
    put_promises(box, [{"id": rec["id"], "digest": digest_of(box, rec), "status": "kept", "why": why, "evidence": law(page)}])
    ai_apply.apply(box.ledger, box.config, check, web, online)
    stored = (common.read_json(box.ledger / "ai" / "promise_assessments.json") or {}).get(rec["id"])
    return stored, (reasons_of(box)[before:] or [""])[-1]


def test_a_number_may_come_from_a_cited_page_that_code_read(box):
    rec = register_promise(box)
    web = Web(act=a_page("In all, 6 512 invented teachers were recruited."), other=a_page("Nothing about that."))
    a, why = open_and_assess(box, rec, web)
    assert why == "" and a["evidence"] == [{**law("act")[0], "opened": "2026-12-24"}]
    assert "Invented filler" not in "".join(p.read_text() for p in box.ledger.rglob("*") if p.is_file())      # the page's text is not kept
    line = common.read_jsonl(box.ledger / "ai" / "runs.jsonl")[-1]
    assert line["links"] == {"read": 1, "gone": 0, "unread": 0}
    a, why = open_and_assess(box, rec, web, "other")
    assert "`why`: the number “6,512” is not in the promise, its target or the stored figures, nor on a cited page that was read" in why


def test_a_pdf_is_a_cited_page_too(box):
    import tiny_pdf
    rec = register_promise(box)
    a, why = open_and_assess(box, rec, Web(act=(200, tiny_pdf.make([["Invented release", "Teachers recruited 6,512"]]))))
    assert why == "" and a["evidence"][0]["opened"] == "2026-12-24"


@pytest.mark.parametrize("answer,needle", [((404, b""), "the site answers 404 (page not found)"), ((410, b""), "410"),
                                            ((200, b"<html><head><title>Page not found</title></head><body><p>Sorry</p></body></html>"), "the page says it was not found"),
                                            ((200, a_page("x")[1], "https://blog.invented.example/act"), "leads to another site")])
def test_a_dead_link_or_one_that_leads_away_refuses_the_item(box, answer, needle):
    rec = register_promise(box)
    a, why = open_and_assess(box, rec, Web(act=answer), why="Invented: it was passed.")
    assert a is None and needle in why


@pytest.mark.parametrize("answer,said", [((403, b""), "the site answered 403"), ((503, b""), "503"), (common.Blocked("no"), "robots.txt"), (TimeoutError("slow"), "could not be reached")])
def test_a_page_that_is_shut_to_a_program_is_accepted_but_marked_unread(box, answer, said, capsys):
    rec = register_promise(box)
    a, why = open_and_assess(box, rec, Web(act=answer), why="Invented: it was passed.")
    assert why == "" and a["evidence"][0]["opened"] == "" and said in capsys.readouterr().out
    # its numbers cannot be checked, so none may come from it
    a, why = open_and_assess(box, rec, Web(act=answer))
    assert "the number “6,512”" in why and "not read" in why


def test_each_address_is_opened_once_in_a_run_and_only_when_needed(box):
    one_, two = register_promise(box), register_promise(box, uid="invented-two")
    web = Web(act=a_page("Passed."))
    put_promises(box, [{"id": r["id"], "digest": digest_of(box, r), "status": "kept", "why": "Invented: it was passed.", "evidence": law("act#section-1")} for r in (one_, two)]
                 + [{"id": "p_000000000000", "digest": "x", "status": "kept", "why": "Invented.", "evidence": law("never")}])
    ai_apply.apply(box.ledger, box.config, False, web)
    assert web.asked == ["https://www.legislation.gov.uk/act"]


def test_the_dry_run_without_a_network_waits_instead_of_refusing(box, capsys):
    rec = register_promise(box)
    a, why = open_and_assess(box, rec, None, check=True)                                        # as in a session that cannot reach the web
    said = capsys.readouterr().out
    assert a is None and why == "" and f"[pending]  promise {rec['id']}: kept; 1 evidence link could not be opened here and will be checked when published" in said
    # what is wrong whatever the page says is refused at once
    put_promises(box, [{"id": rec["id"], "digest": digest_of(box, rec), "status": "kept", "why": "The minister lied.", "evidence": law("act")}])
    ai_apply.apply(box.ledger, box.config, True, None)
    assert "[refused]" in capsys.readouterr().out
    # the interview's findings wait in the same way
    put_interview(box, [good(why="Invented: 77 homes.", evidence=[{"title": "Invented release", "url": "https://www.ons.gov.uk/invented", "kind": "official"}])], summary="1 statement was checked.")
    ai_apply.apply(box.ledger, box.config, True, None)
    said = capsys.readouterr().out
    assert f"[pending]  interview-statement {IV}#0" in said and "[pending]  interview-summary" in said and "[refused]  interview " not in said


def test_offline_makes_no_request_at_all(box, capsys, monkeypatch):
    rec = register_promise(box)
    web = Web(act=a_page("6,512"))
    open_and_assess(box, rec, web, check=True, online=False)
    assert web.asked == [] and "[pending]" in capsys.readouterr().out
    monkeypatch.setattr(common, "Http", lambda **_kw: pytest.fail("a request was made"))
    assert ai_apply.main(["--check", "--offline", "--ledger", str(box.ledger), "--config", str(box.config)]) == 0


@pytest.mark.parametrize("rating", ["misleading", "unsupported"])
def test_a_match_found_misleading_or_unsupported_points_neither_way(box, rating, monkeypatch):
    monkeypatch.setattr(schema, "RATINGS", [*schema.RATINGS, *([] if rating in schema.RATINGS else [rating])])
    st = box.work["statements"][0]
    st["candidates"] = [cand("c_aaaaaaaaaaaa", "true", "True"), cand("c_bbbbbbbbbbbb", "false", "False"), cand("c_dddddddddddd", rating, "Missing context")]
    common.write_json(box.ledger / "ai" / "work" / "interviews" / f"{IV}.json", box.work)
    own = [{"title": "Invented release", "url": "https://www.ons.gov.uk/invented", "kind": "official"}]
    for verdict in ("supported", "contradicted"):
        rejected(box, good(verdict=verdict, data=[], matches=["c_dddddddddddd"], evidence=own), "evidence points the other way")
        (box.ledger / "ai" / "rejected.jsonl").unlink()
    st, reasons = one(box, good(verdict="mixed", data=[], matches=["c_dddddddddddd"]))
    assert reasons == [] and st["ai"]["verdict"] == "mixed"


def test_rejected_log_keeps_the_reason_and_at_most_80_characters(box):
    long_why = "Invented reasoning that goes on. " * 10
    put_interview(box, [good(verdict="guess", why=long_why)])
    run(box)
    row = common.read_jsonl(box.ledger / "ai" / "rejected.jsonl")[0]
    assert set(row) == {"run", "kind", "id", "reason", "item"} and row["id"] == f"{IV}#0" and row["run"] == "2026-12-24"
    assert row["item"] == long_why[:80].strip() and "not on the scale" in row["reason"]


# ---------------------------------------------------------------- end to end

def test_end_to_end_from_queue_entry_to_published_interview(tmp_path, monkeypatch):
    """Queue entry -> work file -> a hand-written inbox file -> ledger/interviews/<id>.json."""
    import embed
    import interviews

    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    monkeypatch.setattr(common, "ROOT", tmp_path)
    monkeypatch.setattr(common, "today", lambda: "2026-12-24")
    monkeypatch.setattr(common, "ROOT", tmp_path)
    ledger, config = tmp_path / "ledger", tmp_path / "config"
    config.mkdir()
    (tmp_path / "invented-programme.txt").write_text(DOC_TEXT, encoding="utf-8")
    for name in ("ai.yml", "evidence_domains.yml"):
        shutil.copy(REAL_CONFIG / name, config / name)
    (config / "checkers.yml").write_text(yaml.safe_dump({"checkers": [{"name": "Invented Checker", "sites": ["checker.invented.example"]}]}))
    ledger_store.upsert_claims([schema.claim(text="Invented unemployment is 4.2 per cent", speaker="Invented Speaker", rating_label="True",
                                             checker="Invented Checker", url="https://checker.invented.example/1", reviewed_on="2026-11-01", country="UK")],
                               via="test", root=ledger)
    embed.build_index(ledger)
    common.write_json(ledger / "series" / "invented-uk-unemployment.json", series(
        "invented-uk-unemployment", "%", [["2025-10", 4.6], ["2026-10", 4.2], ["2026-11", 4.4]], aliases=["unemployment"]))
    (tmp_path / "invented.txt").write_text(
        "Laura Example: Invented question about jobs?\n"
        "Invented Speaker: Invented unemployment is 4.2 per cent. I think that is an invented triumph for the whole country.\n"
        + "".join(f"Laura Example: Invented question {k}?\nInvented Speaker: Invented answer {k}.\n" for k in "ABC")       # intake wants five turns of each
        + "Laura Example: And invented homes?\n"
        "Invented Speaker: We built 300,000 invented homes, far more than the invented target.\n", encoding="utf-8")
    queue = config / "interviews.yml"
    queue.write_text(yaml.safe_dump([{"title": "Invented interview", "date": "2026-11-30", "outlet": "Invented Outlet", "country": "UK",
                                      "url": "https://invented.example/interview", "speakers": ["Invented Speaker"], "licence": "open",
                                      "transcript": "invented.txt"}]))
    assert interviews.prepare(ledger, queue, config)["prepared"] == 1
    iid = interviews.interview_id("https://invented.example/interview")
    work = common.read_json(ledger / "ai" / "work" / "interviews" / f"{iid}.json")
    first = work["statements"][0]
    assert first["candidates"] and first["series"]

    # what the scheduled session would write, by hand
    common.write_json(ledger / "ai" / "inbox" / "interviews" / f"{iid}.json", {
        "id": iid, "model": MODEL, "digest": work["digest"],
        "summary": "Invented Speaker spoke to Invented Outlet on 30 November 2026. 2 statements were checked: 1 was supported and 1 had no evidence.",
        "statements": [
            {"i": 0, "checkworthy": True, "verdict": "supported", "confidence": 0.9, "why": "The invented office published 4.2% for October 2026, as stated.",
             "matches": [first["candidates"][0]["claim_id"]], "data": [{"series": "invented-uk-unemployment", "claimed": 4.2, "period": "2026-10"}]},
            {"i": len(work["statements"]) - 1, "checkworthy": True, "verdict": "no-evidence", "confidence": 0.2,
             "why": "No stored series or fact-check covers invented home building."}]})
    code, line = ai_apply.apply(ledger, config)
    assert code == 0 and line["interviews"] == {"published": [iid], "accepted": 2, "rejected": 0}
    rec = common.read_json(ledger / "interviews" / f"{iid}.json")
    assert rec["summary"].startswith("Invented Speaker spoke") and rec["source_url"] == "https://invented.example/interview"
    assert len(rec["statements"]) == len(work["statements"]) and all(len(s["text"]) <= 400 for s in rec["statements"])
    for s in rec["statements"]:
        assert schema.check_ai_statement(s) == []
        assert set(s) >= {"i", "speaker", "person_id", "text", "checkworthy", "matches", "ai"} and "context" not in s
    checked = [s for s in rec["statements"] if s["ai"]]
    assert [s["ai"]["verdict"] for s in checked] == ["supported", "no-evidence"]
    assert checked[0]["ai"]["evidence"][0]["data"]["agrees"] is True and checked[0]["matches"][0]["url"] == "https://checker.invented.example/1"
    assert all(s["ai"]["reviewed"] is False and s["ai"]["model"] == MODEL for s in checked)
    # the site's own checker accepts the record too
    import validate
    t = validate.Checks()
    validate.check_interview(t, rec, "interviews/test", "Ledger")
    assert t.failures == 0 and sum(t.checked.values()) > 0
    # and the queue no longer lists it
    import ai_queue
    assert ai_queue.refresh_index(ledger, config)["interviews"] == []


# ---------------------------------------------------------------- what is stored is re-checked (validate.py --strict, build.py)

def audit(box):
    import validate
    t = validate.Checks()
    validate.check_ai_ledger(t, box.ledger, box.config)
    return t.failures


def test_what_apply_wrote_passes_the_strict_recheck_and_a_hand_edit_does_not(box, capsys):
    rec = register_promise(box)
    pair_for(box, rec)
    summary_work(box)
    put_summary(box, "Invented Checker has rated 3 statements by Invented Person.")
    put_promises(box, [{"id": rec["id"], "digest": digest_of(box, rec), "status": "broken", "why": "The invented rate was 4.2% against a 4.0% target."}],
                 new=[new_item()])
    put_interview(box, [good(matches=["c_aaaaaaaaaaaa"], evidence=[{"title": "Invented release", "url": "https://www.ons.gov.uk/invented", "kind": "official"}])],
                  summary="Invented Speaker made 1 checked statement.")
    assert run(box)[0] == 0 and reasons_of(box) == []
    assert audit(box) == 0                                                 # everything Apply accepted passes

    path = box.ledger / "interviews" / f"{IV}.json"
    good_file = path.read_text()

    def hand_edit(change, needle):
        iv = json.loads(good_file)
        change(iv)
        common.write_json(path, iv)
        capsys.readouterr()
        assert audit(box) >= 1
        assert needle in capsys.readouterr().out, needle
        path.write_text(good_file)

    ai = lambda iv: iv["statements"][0]["ai"]  # noqa: E731
    hand_edit(lambda iv: ai(iv)["evidence"].append({"title": "Invented blog", "url": "https://blog.invented.example/x", "kind": "official"}),
              "not on the list of allowed evidence sites")
    hand_edit(lambda iv: ai(iv)["evidence"].append({"title": "x", "url": "https://evil.invented.example\\.www.gov.uk/x", "kind": "official"}),
              "not a plainly formed http(s) link")
    hand_edit(lambda iv: ai(iv).update(why="The speaker lied."), "banned word")
    hand_edit(lambda iv: ai(iv)["evidence"][-1].update(opened="yesterday"), "opened")
    hand_edit(lambda iv: ai(iv)["evidence"][-1].update(title="Proof he is a liar"), "an evidence title uses the banned word")
    hand_edit(lambda iv: ai(iv).update(verdict="contradicted"), "evidence points the other way")
    hand_edit(lambda iv: ai(iv).update(verdict="certain"), "not on the scale")
    hand_edit(lambda iv: iv.update(summary="Invented Speaker told a lie."), "banned word")
    hand_edit(lambda iv: iv.update(model="The liar finder"), "model name")
    hand_edit(lambda iv: ai(iv)["evidence"].append({"title": "The interview", "url": iv["source_url"], "kind": "earlier-statement"}), "cites its own source")
    hand_edit(lambda iv: iv["statements"][0]["matches"][0].update(url="https://blog.invented.example/fc"), "not on a listed fact-checker's site")
    assert audit(box) == 0

    for name, change, needle in [
            ("summaries.json", lambda d: d["people"]["uk:99999"].update(text="Invented Person is a liar."), "banned word"),
            ("promise_assessments.json", lambda d: d[rec["id"]].update(status="doomed"), "not on the scale"),
            ("promise_assessments.json", lambda d: d[rec["id"]].update(evidence=[{"title": "x", "url": "https://blog.invented.example/", "kind": "official"}]), "not on the list"),
            ("promise_assessments.json", lambda d: d[rec["id"]].update(evidence=[{"title": "The programme", "url": DOC, "kind": "official"}]), "cites its own source"),
            ("promise_assessments.json", lambda d: d[rec["id"]].update(evidence=[]), "with no evidence link"),
            ("promise_assessments.json", lambda d: d[rec["id"]].update(why="Invented: they deceived everyone."), "banned word")]:
        f = box.ledger / "ai" / name
        before = f.read_text()
        d = json.loads(before)
        change(d)
        common.write_json(f, d)
        capsys.readouterr()
        assert audit(box) >= 1 and needle in capsys.readouterr().out, needle
        f.write_text(before)

    # a promise slipped into the register by hand as if the AI pass had proposed it, with no checked quote
    rows = common.read_jsonl(box.ledger / "promises.jsonl")
    fake = {**next(r for r in rows if r["via"] == "ai-pass"), "id": "p_ffffffffffff", "added_by": {"model": "x", "quote_checked": False}}
    common.write_jsonl(box.ledger / "promises.jsonl", rows + [fake])
    capsys.readouterr()
    assert audit(box) == 1 and "quote was not checked against its document" in capsys.readouterr().out


def test_strict_recheck_fails_closed_without_a_banned_word_list(box, capsys):
    (box.config / "ai.yml").write_text("banned_words: []\n")
    assert audit(box) == 1 and "no AI-written text is accepted without it" in capsys.readouterr().out


def test_validate_strict_runs_the_recheck(box, monkeypatch, capsys):
    import validate
    put_interview(box, [good()])
    run(box)
    iv = common.read_json(box.ledger / "interviews" / f"{IV}.json")
    iv["statements"][0]["ai"]["why"] = "The speaker is a liar."
    common.write_json(box.ledger / "interviews" / f"{IV}.json", iv)
    monkeypatch.setattr(validate, "AI_RULES", box.config)
    monkeypatch.setattr(validate, "AI_CONFIG", box.config / "none.yml")
    capsys.readouterr()
    assert validate.main(["--ledger", str(box.ledger), "--data", str(box.ledger.parent / "nodata"), "--strict"]) == 1
    assert "AI-written text and links pass Apply's rules (strict)" in capsys.readouterr().out

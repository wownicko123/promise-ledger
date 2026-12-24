"""The gate (pipeline/validate.py): a sound ledger and build pass, and each kind of fault is caught and named."""
import json

import pytest

import sample
import validate
from common import read_json, read_jsonl, write_json, write_jsonl
from test_build import add_series_and_pairs, interview


@pytest.fixture(autouse=True)
def no_banned_word_file(tmp_path, monkeypatch):
    """Tests decide for themselves whether a banned-word list exists.

    The strict re-check of AI-written ledger files (validate.check_ai_ledger) reads its rules from a
    folder of its own here: the sample ledger cites example.org sites, which the real allow-list rightly lacks.
    """
    monkeypatch.setattr(validate, "AI_CONFIG", tmp_path / "ai.yml")
    rules = tmp_path / "ai-rules"
    rules.mkdir()
    (rules / "ai.yml").write_text("banned_words: [liar, lied]\n", encoding="utf-8")
    (rules / "evidence_domains.yml").write_text("test: [example.org]\n", encoding="utf-8")
    (rules / "checkers.yml").write_text("checkers: [{name: Checker One, sites: [checker.example.org]}]\n", encoding="utf-8")
    monkeypatch.setattr(validate, "AI_RULES", rules)


@pytest.fixture
def site(tmp_path):
    """A small, sound ledger with every optional part, and its build: (ledger folder, data folder)."""
    ledger = sample.tiny_ledger(tmp_path)
    add_series_and_pairs(ledger)
    pairs = read_json(ledger / "pairs.json")
    write_json(ledger / "pairs.json", {"pairs": pairs["pairs"][:1]})          # drop the pair whose series is missing
    write_json(ledger / "interviews" / "iv_one.json", interview())
    entry = {"text": "A short summary.", "model": "test-model", "generated": "2024-06-20T06:00:00Z", "basis": {"claims": 1, "promises": 0}}
    write_json(ledger / "ai" / "summaries.json", sample.stamp_summaries(
        ledger, {"people": {"us:T000001": entry}, "places": {"US-TX": entry}, "governments": {"us-test-1": entry}}))
    day = [["2024-06-01", 4, 3, 2]]
    write_json(ledger / "reaction.json", {
        "model": "tone-model", "updated": "2024-06-20T06:00:00Z", "min_sample": 50, "caveat": "Tone is not accuracy.",
        "people": {"us:T000001": [{"source": "A network", "query": "Ana Testwell", "n": 9, "from": "2024-06-01", "to": "2024-06-01", "days": day}]},
        "interviews": {"iv_one": [{"source": "Comments", "n": 9, "from": "2024-06-01", "to": "2024-06-01", "days": day}]},
        "attention": {"us:T000001": {"source": "Page views", "article": "Ana Testwell", "days": [["2024-06-01", 120]]}}})
    write_json(ledger / "search" / "index.json", {"model": "m", "revision": "r", "pooling": "cls", "dim": 2, "quant": "int8",
                                                  "years": [{"year": 2024, "n": 1}, {"year": 2023, "n": 0}]})
    write_json(ledger / "search" / "2024.json", {"year": 2024, "rows": [["c_21a1f093e57e", "Unemployment fell to a record low last year.", "mostly-true",
                                                                         "Mostly True", "Checker One", "https://checker.example.org/a1", "Sen. Ana Testwell", "2024-03-05"]]})
    write_json(ledger / "search" / "2023.json", {"year": 2023, "rows": []})
    (ledger / "search" / "2024.bin").write_bytes(bytes([127, 0]))
    (ledger / "search" / "2023.bin").write_bytes(b"")
    out = tmp_path / "out"
    sample.run_build(ledger, out)
    return ledger, out


def check(site, capsys, *flags):
    """Run the validator; give back its exit status and everything it printed."""
    ledger, out = site
    capsys.readouterr()
    code = validate.main(["--ledger", str(ledger), "--data", str(out), *flags])
    return code, capsys.readouterr().out


def edit(path, change):
    """Load a JSON file, let `change` alter it, and write it back."""
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    write_json(path, data)


def edit_lines(path, change):
    rows = read_jsonl(path)
    change(rows)
    write_jsonl(path, rows)


def claim_file(out):
    return out / "claims" / "2024.json"


def promise_called(doc, title):
    return next(p for p in doc["promises"] if p["title"] == title)


# ---------------------------------------------------------------- a sound build

def test_a_sound_ledger_and_build_pass_even_in_strict_mode(site, capsys):
    code, said = check(site, capsys)
    assert code == 0 and "PASSED" in said and "FAIL" not in said
    code, said = check(site, capsys, "--strict")
    assert code == 0 and "PASSED" in said and "(strict)" in said
    for line in ("Ledger", "Site data", "every JSON file parses", "counts match what the files hold", "site data:"):
        assert line in said                                        # the summary table and the total size are printed


def test_an_empty_first_build_passes(tmp_path, capsys):
    import build as build_step
    out = tmp_path / "out"
    assert build_step.main(["--ledger", str(tmp_path / "none"), "--out", str(out)]) == 0
    capsys.readouterr()
    assert validate.main(["--ledger", str(tmp_path / "none"), "--data", str(out), "--strict"]) == 0


def test_a_missing_data_folder_fails(tmp_path, capsys):
    assert validate.main(["--ledger", str(tmp_path / "none"), "--data", str(tmp_path / "nowhere")]) == 1
    assert "does not exist" in capsys.readouterr().out


# ---------------------------------------------------------------- faults in the ledger

def test_a_claim_without_a_source_url_is_caught(site, capsys):
    edit_lines(site[0] / "claims" / "2024.jsonl", lambda rows: rows[0].update(url=""))
    code, said = check(site, capsys)
    assert code == 1 and "no source url" in said and "claims/2024.jsonl line 1" in said and "FAILED" in said


def test_a_promise_without_a_source_url_is_caught(site, capsys):
    edit_lines(site[0] / "promises.jsonl", lambda rows: rows[0].update(url="ftp://tracker.example.org/p"))
    code, said = check(site, capsys)
    assert code == 1 and "no http(s) source URL" in said and "promises.jsonl line 1" in said


def test_an_off_scale_rating_in_the_ledger_is_caught(site, capsys):
    edit_lines(site[0] / "claims" / "2024.jsonl", lambda rows: rows[0].update(rating="pants-on-fire"))
    code, said = check(site, capsys)
    assert code == 1 and "rating 'pants-on-fire' not on the scale" in said


def test_an_off_scale_status_in_the_ledger_is_caught(site, capsys):
    edit_lines(site[0] / "promises.jsonl", lambda rows: rows[0].update(status="done"))
    code, said = check(site, capsys)
    assert code == 1 and "status 'done' not on the scale" in said


def test_a_repeated_id_is_caught(site, capsys):
    edit_lines(site[0] / "claims" / "2024.jsonl", lambda rows: rows.append(dict(rows[0])))
    code, said = check(site, capsys)
    assert code == 1 and "this claim id is already used" in said and "the same URL and text are already in the ledger" in said


def test_a_repeated_roster_id_is_caught(site, capsys):
    write_jsonl(site[0] / "people" / "us-state-CA.jsonl", [sample.SENATOR])
    code, said = check(site, capsys)
    assert code == 1 and "this person id is already used" in said


def test_a_roster_line_that_fails_the_schema_is_caught(site, capsys):
    edit_lines(site[0] / "people" / "us-federal.jsonl", lambda rows: rows[0].update(level="county", links=[{"label": "x", "url": "www.example.org"}]))
    code, said = check(site, capsys)
    assert code == 1 and "level 'county'" in said and "a link is not an http(s) URL" in said


def test_a_record_dated_in_the_future_is_caught(site, capsys):
    edit_lines(site[0] / "claims" / "2024.jsonl", lambda rows: rows[0].update(reviewed_on="2099-01-01"))
    code, said = check(site, capsys)
    assert code == 1 and "dated after today: reviewed_on=2099-01-01" in said


def test_a_review_dated_to_the_month_passes_only_when_its_address_gives_that_month(site, capsys):
    file = site[0] / "claims" / "2024.jsonl"
    edit_lines(file, lambda rows: rows[0].update(reviewed_on="2024-04", said_on="", url="https://checker.example.org/2024/04/a2/"))
    code, said = check(site, capsys)
    assert code == 0 and "FAIL" not in said
    edit_lines(file, lambda rows: rows[0].update(reviewed_on="2024-05"))
    code, said = check(site, capsys)
    assert code == 1 and "reviewed_on is a month that the review's address does not give" in said
    edit_lines(file, lambda rows: rows[0].update(reviewed_on="2099-04", url="https://checker.example.org/2099/04/a2/"))
    code, said = check(site, capsys)
    assert code == 1 and "dated after today: reviewed_on=2099-04" in said


def test_a_finding_filed_under_the_wrong_rating_is_caught(site, capsys):
    """Misleading and unsupported are ratings like the others: each must follow from the fact-checker's own label."""
    file = site[0] / "claims" / "2024.jsonl"
    edit_lines(file, lambda rows: rows[0].update(rating_label="Misleading", rating="misleading"))
    edit_lines(file, lambda rows: rows[1].update(rating_label="No evidence", rating="unsupported"))
    assert check(site, capsys)[0] == 0
    edit_lines(file, lambda rows: rows[0].update(rating="false"))
    code, said = check(site, capsys)
    assert code == 1 and "rating does not match the checker's label" in said


def test_history_for_a_promise_that_does_not_exist_is_caught(site, capsys):
    edit_lines(site[0] / "promise_history.jsonl", lambda rows: rows.append(
        {"id": "p_000000000000", "date": "2024-01-01", "status": "kept", "status_label": "Kept", "title": "", "url": "", "kind": "change"}))
    code, said = check(site, capsys)
    assert code == 1 and "no promise has this id" in said


def test_an_ai_verdict_without_evidence_is_caught(site, capsys):
    edit(site[0] / "interviews" / "iv_one.json", lambda iv: iv["statements"][1]["ai"].update(evidence=[]))
    code, said = check(site, capsys)
    assert code == 1 and "ai verdict without linked evidence" in said and "interviews/iv_one.json statement 1" in said


def test_an_ai_verdict_without_model_or_reviewed_flag_is_caught(site, capsys):
    def strip(iv):
        iv["statements"][1]["ai"]["model"] = ""
        del iv["statements"][2]["ai"]["reviewed"]
    edit(site[0] / "interviews" / "iv_one.json", strip)
    code, said = check(site, capsys)
    assert code == 1 and "ai verdict without model name" in said and "ai verdict without reviewed flag" in said


def test_official_data_evidence_must_carry_its_comparison(site, capsys):
    bare = {"kind": "official-data", "title": "A rate", "url": "https://stats.example.org/rate"}
    edit(site[0] / "interviews" / "iv_one.json", lambda iv: iv["statements"][1]["ai"]["evidence"].append(bare))
    code, said = check(site, capsys)
    assert code == 1 and "official-data evidence without its comparison" in said
    full = {**bare, "data": {"series": "uk-rate", "claimed": 2.0, "published": 2.3, "unit": "%", "period": "2015-02", "tolerance": 0.1, "agrees": False}}
    edit(site[0] / "interviews" / "iv_one.json", lambda iv: iv["statements"][1]["ai"]["evidence"].__setitem__(-1, full))
    assert check(site, capsys)[0] == 0


def test_a_statement_over_400_characters_is_caught(site, capsys):
    edit(site[0] / "interviews" / "iv_one.json", lambda iv: iv["statements"][0].update(text="x" * 401))
    code, said = check(site, capsys)
    assert code == 1 and "text is 401 characters" in said
    edit(site[0] / "interviews" / "iv_one.json", lambda iv: iv["statements"][0].update(text="x" * 400))
    assert check(site, capsys)[0] == 0


def test_excerpts_may_only_hold_checked_statements(site, capsys):
    edit(site[0] / "interviews" / "iv_one.json", lambda iv: iv.update(licence="excerpts"))
    code, said = check(site, capsys)
    assert code == 1 and "licence is excerpts but 1 statement(s) are not checkworthy" in said
    edit(site[0] / "interviews" / "iv_one.json", lambda iv: iv.update(licence="all rights reserved"))
    code, said = check(site, capsys)
    assert code == 1 and "not open or excerpts" in said


def test_a_statement_that_is_not_checkable_may_not_carry_a_verdict(site, capsys):
    edit(site[0] / "interviews" / "iv_one.json", lambda iv: iv["statements"][1].update(checkworthy=False))
    code, said = check(site, capsys)
    assert code == 1 and "not checkworthy, yet it has matches or an AI verdict" in said


def test_a_search_index_that_does_not_fit_its_vectors_is_caught(site, capsys):
    (site[0] / "search" / "2024.bin").write_bytes(bytes([1, 2, 3]))
    code, said = check(site, capsys)
    assert code == 1 and "search/2024.bin" in said and "1 rows × 2 should be 2" in said


def test_a_search_row_for_an_unknown_claim_is_caught(site, capsys):
    edit(site[0] / "search" / "2024.json", lambda doc: doc["rows"][0].__setitem__(0, "c_000000000000"))
    code, said = check(site, capsys)
    assert code == 1 and "not claims in the ledger" in said


# ---------------------------------------------------------------- faults in the built site data

def test_a_dangling_person_id_is_caught(site, capsys):
    edit(claim_file(site[1]), lambda doc: doc["claims"][0].update(person_id="us:NOPE"))
    code, said = check(site, capsys)
    assert code == 1 and "person_id 'us:NOPE' is not in the people files" in said


def test_a_dangling_person_id_on_a_promise_or_speaker_is_caught(site, capsys):
    edit(site[1] / "promises.json", lambda doc: doc["promises"][0].update(person_id="uk:999999"))
    edit(site[1] / "interviews" / "iv_one.json", lambda iv: iv["speakers"][0].update(person_id="us:NOPE"))
    code, said = check(site, capsys)
    assert code == 1 and "person_id 'uk:999999' is not in the people files" in said and "person_id 'us:NOPE' is not in the people files" in said


def test_a_dangling_claim_or_promise_id_is_caught(site, capsys):
    edit(site[1] / "interviews" / "iv_one.json", lambda iv: iv["statements"][1]["matches"][0].update(claim_id="c_000000000000"))
    edit(site[1] / "people" / "records" / "usst-gov-tx.json", lambda rec: rec["promises"].append("p_000000000000"))
    code, said = check(site, capsys)
    assert code == 1 and "which is not a claim in the data" in said and "lists a promise that is not this person's" in said


def test_an_off_scale_rating_in_the_site_data_is_caught(site, capsys):
    edit(claim_file(site[1]), lambda doc: doc["claims"][0].update(rating="lie"))
    edit(site[1] / "promises.json", lambda doc: doc["promises"][3].update(status="done"))
    code, said = check(site, capsys)
    assert code == 1 and "rating 'lie' is not on the scale" in said and "status 'done' is not on the scale" in said


def test_counts_that_do_not_match_the_files_are_caught(site, capsys):
    edit(site[1] / "meta.json", lambda meta: meta["counts"].update(claims=7, people_current=1))
    code, said = check(site, capsys)
    assert code == 1 and "counts.claims is 7, the files hold 6" in said and "counts.people_current is 1, the files hold 6" in said


def test_a_claim_missing_from_its_year_file_is_caught(site, capsys):
    edit(claim_file(site[1]), lambda doc: doc["claims"].pop())
    code, said = check(site, capsys)
    assert code == 1 and "claims/index.json" in said and "counts.claims is 6, the files hold 5" in said


def test_a_url_that_is_not_http_is_caught(site, capsys):
    edit(claim_file(site[1]), lambda doc: doc["claims"][0].update(url="javascript:alert(1)"))
    code, said = check(site, capsys)
    assert code == 1 and "url is 'javascript:alert(1)'" in said and "claim has no http(s) url" in said


def test_any_web_address_field_is_checked(site, capsys):
    edit(site[1] / "interviews" / "iv_one.json", lambda iv: iv.update(source_url="file:///etc/passwd"))
    edit(site[1] / "people" / "us-federal.json", lambda doc: doc["people"][0]["links"][0].update(url="//example.org"))
    code, said = check(site, capsys)
    assert code == 1 and "source_url is 'file:///etc/passwd'" in said and "url is '//example.org'" in said


def test_a_file_that_does_not_parse_is_caught(site, capsys):
    (site[1] / "pairs.json").write_text('{"pairs": [', encoding="utf-8")
    code, said = check(site, capsys)
    assert code == 1 and "pairs.json: does not parse" in said and "file is missing or does not parse" in said


def test_a_missing_required_file_or_key_is_caught(site, capsys):
    (site[1] / "places" / "uk.json").unlink()
    edit(claim_file(site[1]), lambda doc: doc["claims"][0].pop("rating_label"))
    code, said = check(site, capsys)
    assert code == 1 and "places/uk.json: file is missing" in said and "claim is missing rating_label" in said


def test_a_file_over_20_mb_is_caught(site, capsys):
    (site[1] / "search" / "2022.bin").write_bytes(b"\0" * (20 * 1024 * 1024 + 1))
    code, said = check(site, capsys)
    assert code == 1 and "search/2022.bin: 21.0 MB" in said


def test_reaction_may_hold_only_counts(site, capsys):
    edit(site[1] / "reaction.json", lambda r: r["people"]["us:T000001"][0].update(text="what someone posted", user="@someone"))
    code, said = check(site, capsys)
    assert code == 1 and "unexpected keys ['text', 'user']: only totals may be stored" in said


def test_reaction_rows_must_be_numbers(site, capsys):
    edit(site[1] / "reaction.json", lambda r: r["people"]["us:T000001"][0].update(days=[["2024-06-01", "many", 3, 2]]))
    edit(site[1] / "reaction.json", lambda r: r["attention"]["us:T000001"].update(days=[["2024-06-01", "lots"]], comment="hello"))
    code, said = check(site, capsys)
    assert code == 1 and "a days row is not [date, positive, neutral, negative] counts" in said and "unexpected keys ['comment']" in said


def test_reaction_for_someone_unknown_is_caught(site, capsys):
    edit(site[1] / "reaction.json", lambda r: r["people"].update({"us:NOPE": []}))
    code, said = check(site, capsys)
    assert code == 1 and "an entry is for a person who is not in the people files" in said


# ---------------------------------------------------------------- states and nations, deadlines, opened links

def test_a_register_promise_must_name_a_government_or_a_place(site, capsys):
    edit(site[1] / "promises.json", lambda doc: promise_called(doc, "Publish the accounts every year").update(level="national"))
    code, said = check(site, capsys)
    assert code == 1 and "a register promise with no national government must name its level and its state or nation" in said
    edit(site[1] / "promises.json", lambda doc: promise_called(doc, "Publish the accounts every year").update(level="galactic"))
    code, said = check(site, capsys)
    assert code == 1 and "level 'galactic'" in said


def test_a_deadline_must_be_a_date(site, capsys):
    edit(site[1] / "promises.json", lambda doc: promise_called(doc, "Publish the accounts every year").update(deadline="soon"))
    code, said = check(site, capsys)
    assert code == 1 and "deadline 'soon' is not a date" in said


def test_a_nations_promise_list_must_match_its_count_and_the_promises(site, capsys):
    known = read_json(site[1] / "promises.json")["promises"][0]["id"]
    for ids, n, fault in ((["p_000000000000"], 1, "lists a promise that is not in promises.json"), ([known], 0, "promise list does not match the nation's promise count")):
        edit(site[1] / "places" / "uk.json", lambda doc: doc["nations"][2].update(promise_ids=ids, promises={"n": n, "statuses": {"not-rated": n} if n else {}}))
        code, said = check(site, capsys)
        assert code == 1 and fault in said, fault


def test_the_day_a_link_was_opened_must_be_a_day_that_has_been(site, capsys):
    def stamp(value):
        edit(site[1] / "promises.json", lambda doc: promise_called(doc, "Open ten new schools")["ai"]["evidence"][0].update(opened=value))
        return check(site, capsys)
    for fine in ("", "2024-06-20"):
        assert stamp(fine)[0] == 0, fine
    for wrong in ("yes", "2999-01-01", True, None):
        code, said = stamp(wrong)
        assert code == 1 and "an evidence item's `opened` is not a date" in said, wrong


# ---------------------------------------------------------------- who rated a promise

def test_an_ai_rated_promise_needs_reason_evidence_model_and_flag(site, capsys):
    def spoil(doc):
        ai = promise_called(doc, "Open ten new schools")["ai"]
        ai.update(evidence=[], why="word " * 61, model="", run="yesterday")
        del ai["reviewed"]
    edit(site[1] / "promises.json", spoil)
    code, said = check(site, capsys)
    assert code == 1
    for fault in ("ai block is missing reviewed", "ai reason is 61 words, over the limit of 60", "ai block without model name",
                  "ai run date 'yesterday'", "ai block without reviewed flag", "ai status without a linked piece of evidence"):
        assert fault in said, fault


def test_an_ai_rated_promise_without_its_ai_block_is_caught(site, capsys):
    edit(site[1] / "promises.json", lambda doc: promise_called(doc, "Open ten new schools").pop("ai"))
    code, said = check(site, capsys)
    assert code == 1 and "rated by AI, yet there is no ai block" in said


def test_an_ai_assessment_of_not_rated_needs_no_evidence(site, capsys):
    def soften(doc):
        p = promise_called(doc, "Open ten new schools")
        p["status"] = p["ai"]["status"] = "not-rated"
        p["ai"]["evidence"] = []
    edit(site[1] / "promises.json", soften)
    edit(site[1] / "people" / "us-state-TX.json", lambda doc: [p["promises"].update(statuses={"not-rated": 2}) for p in doc["people"] if p["id"] == "usst:gov-tx"])
    edit(site[1] / "places" / "us.json", lambda doc: doc["states"][0]["promises"].update(statuses={"not-rated": 2}))
    edit(site[1] / "places" / "us" / "TX.json", lambda doc: doc["state"]["promises"].update(statuses={"not-rated": 2}))
    assert check(site, capsys)[0] == 0


def test_a_tracker_rated_promise_needs_the_tracker_s_own_label(site, capsys):
    edit(site[1] / "promises.json", lambda doc: promise_called(doc, "Cut hospital waiting lists").update(status_label=""))
    code, said = check(site, capsys)
    assert code == 1 and "rated by a tracker, yet the tracker or its own label is missing" in said


def test_a_promise_not_yet_rated_may_not_carry_a_status(site, capsys):
    edit(site[1] / "promises.json", lambda doc: promise_called(doc, "Publish the accounts every year").update(status="broken"))
    code, said = check(site, capsys)
    assert code == 1 and "not yet rated, yet it carries a status or a label" in said


def test_rated_by_must_be_one_of_the_three(site, capsys):
    edit(site[1] / "promises.json", lambda doc: promise_called(doc, "Freeze rail fares").update(rated_by="the internet"))
    code, said = check(site, capsys)
    assert code == 1 and "rated_by is 'the internet'" in said


# ---------------------------------------------------------------- banned words in AI-written text

def test_banned_words_are_caught_as_whole_words_only(site, capsys):
    validate.AI_CONFIG.write_text("banned_words: [liar, lying, lied, dishonest]\n", encoding="utf-8")
    assert check(site, capsys)[0] == 0
    edit(site[1] / "summaries.json", lambda s: s["people"]["us:T000001"].update(text="A familiar story about underlying costs and a belied hope."))
    assert check(site, capsys)[0] == 0                             # "familiar", "underlying" and "belied" are not the banned words
    edit(site[1] / "summaries.json", lambda s: s["places"]["US-TX"].update(text="The senator LIED about it."))
    edit(site[1] / "promises.json", lambda doc: promise_called(doc, "Open ten new schools")["ai"].update(why="The governor is a liar."))
    edit(site[1] / "interviews" / "iv_one.json", lambda iv: iv["statements"][1]["ai"].update(why="A dishonest answer."))
    code, said = check(site, capsys)
    assert code == 1 and "the summary uses a banned word: 'LIED'" in said
    assert "the AI reason uses a banned word: 'liar'" in said and "the AI reason uses a banned word: 'dishonest'" in said


def test_a_banned_phrase_matches_whatever_the_spacing(site, capsys):
    validate.AI_CONFIG.write_text("banned_words: ['lies about']\n", encoding="utf-8")
    edit(site[1] / "summaries.json", lambda s: s["governments"]["us-test-1"].update(text="The flies about the room; it relies about half on tax."))
    assert check(site, capsys)[0] == 0
    edit(site[1] / "summaries.json", lambda s: s["governments"]["us-test-1"].update(text="The minister lies  About the figures."))
    code, said = check(site, capsys)
    assert code == 1 and "the summary uses a banned word" in said


def test_the_word_limit_for_an_ai_reason_follows_the_config(site, capsys):
    validate.AI_CONFIG.write_text("max_words: {why: 5}\n", encoding="utf-8")
    code, said = check(site, capsys)
    assert code == 1 and "ai reason is 9 words, over the limit of 5" in said


def test_a_missing_banned_word_file_is_said_plainly(site, capsys):
    code, said = check(site, capsys)
    assert code == 0 and "ai.yml is absent or lists no banned_words" in said


# ---------------------------------------------------------------- strict mode

def test_preview_data_is_refused_in_strict_mode_only(site, capsys):
    edit(site[1] / "meta.json", lambda meta: meta.update(preview=True))
    code, said = check(site, capsys)
    assert code == 0 and "meta.preview is true" in said
    code, said = check(site, capsys, "--strict")
    assert code == 1 and "preview is true: this is invented test data and must not be published" in said


@pytest.mark.parametrize("marked", ["Invented claim 0421 about housing figures (test data)", "Said by Invented Person Bakemo",
                                    "See https://checker-a.invented.example/2024/claim", "Invented tracker 7"])
def test_a_preview_marker_is_refused_in_strict_mode(site, capsys, marked):
    edit(claim_file(site[1]), lambda doc: doc["claims"][0].update(title=marked))
    assert check(site, capsys)[0] == 0
    code, said = check(site, capsys, "--strict")
    assert code == 1 and "holds invented test data" in said and "claims/2024.json" in said


def test_a_preview_marker_in_the_ledger_is_refused_in_strict_mode(site, capsys):
    edit_lines(site[0] / "promises.jsonl", lambda rows: rows[0].update(quote="Invented quote 0001: we will act (test data)"))
    assert check(site, capsys)[0] == 0
    code, said = check(site, capsys, "--strict")
    assert code == 1 and "promises.jsonl: holds invented test data" in said


def test_the_everyday_word_invented_is_not_a_marker(site, capsys):
    real = "He said his opponent invented the figure; fact-checkers call it an invented claim about a test (data pending)."
    edit(claim_file(site[1]), lambda doc: doc["claims"][0].update(text=real, title="Invented quote attributed to a senator"))
    code, said = check(site, capsys, "--strict")
    assert code == 0, said

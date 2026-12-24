"""The record shapes and the checks every record must pass (pipeline/schema.py)."""
import schema
from sample import claim, person, promise


def good_claim(**kw):
    base = dict(text="Crime fell by a tenth.", speaker="Ana Testwell", rating_label="Mostly False", checker="Checker One",
                url="https://checker.example.org/x", reviewed_on="2024-01-05", country="US")
    return claim(**{**base, **kw})


def good_promise(**kw):
    base = dict(title="Build a bridge", made_by="Ana Testwell", status_label="Promise Kept", tracker="Tracker One",
                url="https://tracker.example.org/p", country="US")
    return promise(**{**base, **kw})


# ---- labels

def test_source_wording_maps_to_the_common_scale():
    assert schema.norm_rating("Pants on Fire!") == "false"
    assert schema.norm_rating("mostly  TRUE") == "mostly-true"
    assert schema.norm_rating("Half True") == "mixed"
    assert schema.norm_status("Promise Kept") == "kept"
    assert schema.norm_status("in the works") == "in-progress"
    assert schema.norm_status("Compromise") == "partly-kept"


def test_unknown_wording_is_never_guessed():
    assert schema.norm_rating("Bottomless Pinocchio") == "unrated"
    assert schema.norm_rating("Misleading") == "unrated"
    assert schema.norm_rating("") == "unrated"
    assert schema.norm_status("Sort of done") == "not-rated"
    assert not schema.known_label("Bottomless Pinocchio", "rating")
    assert schema.known_label("pants on fire", "rating")
    assert schema.known_label("Stalled", "status")
    assert not schema.known_label("Stalled", "rating")


# ---- claims

def test_claim_builder_gives_a_stable_id_and_leaves_linking_to_the_build():
    a, b = good_claim(), good_claim(speaker="Somebody Else")
    assert a["id"] == b["id"] and a["id"].startswith("c_") and len(a["id"]) == 14     # the id comes from URL and text only
    assert good_claim(text="Crime fell by a fifth.")["id"] != a["id"]
    assert a["person_id"] is None
    assert a["rating"] == "mostly-false" and a["rating_label"] == "Mostly False"
    assert schema.check_claim(a) == []


def test_claim_text_is_cut_to_the_limit():
    long = good_claim(text="word " * 200)
    assert len(long["text"]) <= schema.LIMITS["text"] and long["text"].endswith("…")
    assert schema.check_claim(long) == []


def test_claim_without_a_source_url_is_rejected():
    for bad in ("", "ftp://checker.example.org/x", "javascript:alert(1)", "checker.example.org/x"):
        assert "no source url" in schema.check_claim(good_claim(url=bad))


def test_claim_rating_must_be_on_the_scale_and_match_its_label():
    c = good_claim()
    assert any("not on the scale" in e for e in schema.check_claim({**c, "rating": "pants-on-fire"}))
    assert "rating does not match the checker's label" in schema.check_claim({**c, "rating": "true"})
    assert "rated without the checker's own label" in schema.check_claim({**c, "rating": "false", "rating_label": ""})
    assert schema.check_claim(good_claim(rating_label="")) == []          # no label is allowed: it stays unrated


def test_claim_needs_checker_country_text_and_real_dates():
    c = good_claim()
    assert "no fact-checker named" in schema.check_claim({**c, "checker": ""})
    assert "no claim text" in schema.check_claim({**c, "text": ""})
    assert any(e.startswith("country") for e in schema.check_claim({**c, "country": "FR"}))
    assert "bad date in reviewed_on" in schema.check_claim({**c, "reviewed_on": "2024-02-30"})
    assert "bad date in said_on" in schema.check_claim({**c, "said_on": "last Tuesday"})
    assert "bad id" in schema.check_claim({**c, "id": "c_xyz"})
    assert good_claim(reviewed_on="2024-02-30")["reviewed_on"] == ""       # the builder drops a date that is not real


# ---- promises

def test_promise_builder_and_check():
    p = good_promise()
    assert p["id"].startswith("p_") and p["status"] == "kept" and p["person_id"] is None and p["gov"] == ""
    assert schema.check_promise(p) == []
    assert good_promise()["id"] == p["id"]                                  # the id comes from the URL


def test_register_promises_from_one_document_get_their_own_ids():
    doc = "https://documents.example.org/programme"
    a = good_promise(url=doc, uid="bridge", status_label="", tracker="Promise ledger register")
    b = good_promise(url=doc, uid="tunnel", status_label="", tracker="Promise ledger register")
    assert a["id"] != b["id"] and a["status"] == "not-rated" and a["status_label"] == ""
    assert schema.check_promise(a) == [] and schema.check_promise(b) == []
    assert good_promise(tracker_url="https://tracker.example.org/t")["tracker_url"] == "https://tracker.example.org/t"
    assert good_promise(tracker_url="not a link")["tracker_url"] == ""


def test_promise_faults_are_named():
    p = good_promise()
    assert "no source url" in schema.check_promise({**p, "url": ""})
    assert "no tracker named" in schema.check_promise({**p, "tracker": ""})
    assert "no title" in schema.check_promise({**p, "title": ""})
    assert any("not on the scale" in e for e in schema.check_promise({**p, "status": "done"}))
    assert "status does not match the tracker's label" in schema.check_promise({**p, "status": "broken"})
    assert "bad date in updated_on" in schema.check_promise({**p, "updated_on": "2024-13-01"})


def test_a_promise_may_carry_its_deadline_and_name_a_place():
    p = good_promise(deadline="2028-12-31", deadline_note="end of 2028 " * 10)
    assert p["deadline"] == "2028-12-31" and len(p["deadline_note"]) <= 80 and schema.check_promise(p) == []
    assert good_promise(deadline="by 2028")["deadline"] == ""                 # the builder drops a date that is not real
    assert "bad date in deadline" in schema.check_promise({**p, "deadline": "2028"})
    assert schema.check_promise({k: v for k, v in good_promise().items() if not k.startswith("deadline")}) == []      # records from before the field existed
    state = {**good_promise(area="TX", level="state"), "government": "Governor of Texas, Gil Governo"}
    assert schema.check_promise(state) == []
    assert any(e.startswith("level") for e in schema.check_promise({**state, "level": "galactic"}))
    for lacks in ({"area": ""}, {"level": "national"}):
        assert any("no state, nation or level is given" in e for e in schema.check_promise({**state, **lacks})), lacks


# ---- the roster

def test_roster_record_check():
    p = person("us:T000001", "Ana Testwell", "US Senate", area="TX")
    assert schema.check_person(p) == []
    assert "bad id" in schema.check_person({**p, "id": "T000001"})
    assert "no name" in schema.check_person({**p, "name": ""})
    assert "no roles" in schema.check_person({**p, "roles": []})
    assert "no body" in schema.check_person({**p, "body": ""})
    assert any(e.startswith("level") for e in schema.check_person({**p, "level": "county"}))
    assert "bad role date" in schema.check_person({**p, "roles": [{**p["roles"][0], "start": "2019"}]})


# ---- AI findings

def statement(**ai):
    base = {"verdict": "contradicted", "confidence": 0.7, "why": "The published figure is higher.",
            "evidence": [{"title": "Statistics office", "url": "https://stats.example.org/x", "kind": "official"}],
            "model": "test-model", "run": "2024-06-20", "reviewed": False}
    return {"i": 0, "text": "It was two per cent.", "checkworthy": True, "ai": {**base, **ai}}


def test_ai_finding_with_evidence_model_and_flag_passes():
    assert schema.check_ai_statement(statement()) == []
    assert schema.check_ai_statement({"i": 1, "text": "Good evening.", "checkworthy": False, "ai": None}) == []
    assert schema.check_ai_statement(statement(verdict="no-evidence", evidence=[])) == []   # saying "nothing found" needs no link


def test_ai_verdict_without_evidence_is_rejected():
    for verdict in ("supported", "mixed", "contradicted"):
        assert "ai verdict without linked evidence" in schema.check_ai_statement(statement(verdict=verdict, evidence=[]))
    unlinked = [{"title": "Trust me", "url": "", "kind": "official"}]
    assert "ai verdict without linked evidence" in schema.check_ai_statement(statement(evidence=unlinked))


def test_ai_verdict_needs_scale_model_and_reviewed_flag():
    assert any("ai verdict 'lying'" in e for e in schema.check_ai_statement(statement(verdict="lying")))
    assert "ai verdict without model name" in schema.check_ai_statement(statement(model=""))
    assert "ai verdict without reviewed flag" in schema.check_ai_statement(statement(reviewed=None))

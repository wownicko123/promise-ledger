"""Whose fact-checks the ledger keeps (pipeline/scope.py). Every name here is invented."""
import json

import common
import factchecks as fc
import ledger as ledger_store
import schema
from scope import Scope

from link import Linker

CHECKERS = [{"name": "Invented Checker", "country": "US"}, {"name": "Invented Broadcaster", "country": "UK", "also_covers": ["US"]},
            {"name": "Invented NI Checker", "country": "UK", "area": "Northern Ireland"}]


def someone(pid, name, body, country="US", level="national", area="", aliases=(), start="2015-01-03", end=""):
    return {"id": pid, "name": name, "aliases": list(aliases), "country": country, "level": level, "body": body, "area": area,
            "roles": [{"body": body, "area": area, "start": start, "end": end}]}


ROSTER = [
    someone("us:S1", "José Álvarez", "US Senate", area="TX", aliases=["Joe Alvarez"]),
    someone("uk:9", "Lord Invented", "House of Lords", "UK", aliases=["David Invented"]),
    someone("uk:7", "Terry Backbench", "House of Commons", "UK", area="England"),
    someone("us:H1", "Morgan Twoplaces", "US House", area="AL"),
    someone("usst:1", "Morgan Twoplaces", "Ohio House", level="state", area="OH"),
    someone("usst:2", "Robin Statehouse", "Illinois Senate", level="state", area="IL"),
    someone("uk:5", "Casey Assembly", "Northern Ireland Assembly", "UK", level="devolved", area="Northern Ireland"),
    someone("us:H3", "Alex Cameback", "US House", area="FL", start="2013-01-03", end="2018-09-10"),
    someone("usst:3", "Alex Cameback", "Governor", level="state", area="FL", start="2019-01-08"),
]
LISTED = ["Invented Party", "The Invented Office", "Robin Candidate Jr."]


def scope_of(links=None):
    return Scope(ROSTER, LISTED, Linker(ROSTER, aliases={}, claim_links=links or {}, checkers=CHECKERS))


def rec(speaker, n=1, country="US", checker="Invented Checker", said="2026-02-20"):
    return schema.claim(text=f"Invented claim {n} about invented things", speaker=speaker, rating_label="False", checker=checker,
                        url=f"https://checker.invented.example/{n}", said_on=said, reviewed_on="2026-03-01", country=country)


def test_office_holders_parties_and_listed_figures_are_kept():
    s = scope_of()
    for name in ("José Álvarez", "Sen. Jose Alvarez", "Joe Alvarez", "invented party", "The Invented Party",
                 "Invented Party (IP)", "Invented Office", "Robin Candidate Jr."):
        assert s.keep(rec(name)), name
    assert s.keep(rec("Lord Invented", country="UK"))
    assert s.listed_as("the invented party (IP)") == "Invented Party" and s.listed_as("Pat Private") == ""


def test_viral_posts_accounts_and_private_people_are_left_out():
    s = scope_of()
    for name in ("", "Facebook posts", "Viral image", "Social media users", "Pat Private", "@patprivate", "Alvarez", "Invented", "Bloggers"):
        assert not s.keep(rec(name)), name
    for bad in (None, "José Álvarez", 7, {}, {"speaker": None}, {"speaker": 7}):
        assert not s.keep(bad), bad


def test_a_private_person_who_only_shares_a_name_with_a_politician_is_left_out():
    s = scope_of()
    assert not s.keep(rec("Robin Statehouse"))                             # a parent in an advert, a state senator's namesake
    assert not s.keep(rec("Terry Backbench"))                              # a doctor in a US viral video, an MP's namesake
    assert not s.keep(rec("José Álvarez Jr."))                             # a senator's son
    assert s.keep(rec("Terry Backbench", country="UK"))


def test_a_name_two_politicians_share_is_kept_without_a_link():
    s = scope_of()
    r = rec("Morgan Twoplaces")
    assert s.keep(r) and s.linker.match_claim(r) is None


def test_one_record_can_be_tied_to_a_person_or_to_nobody_by_hand():
    a, b = rec("Robin Statehouse", 1), rec("José Álvarez", 2)
    s = scope_of({a["id"]: "usst:2", b["id"]: None})
    assert s.keep(a) and s.linker.match_claim(a) == "usst:2"
    assert not s.keep(b) and s.linker.match_claim(b) is None
    assert s.keep(rec("José Álvarez", 3)) and not s.keep(rec("Robin Statehouse", 4))        # only that one record


def test_what_a_checker_covers_decides_who_a_name_can_mean():
    s = scope_of()
    assert s.linker.match_claim(rec("José Álvarez", country="UK", checker="Invented Broadcaster")) == "us:S1"
    assert s.linker.match_claim(rec("José Álvarez", country="UK", checker="Invented NI Checker")) is None
    assert s.linker.match_claim(rec("Casey Assembly", country="UK", checker="Invented NI Checker")) == "uk:5"
    assert s.linker.match_claim(rec("Casey Assembly", country="UK", checker="Invented Broadcaster")) is None
    assert s.linker.match_claim(rec("Terry Backbench", country="UK", checker="Invented NI Checker")) == "uk:7"   # an MP named by a regional checker


def test_the_office_held_on_the_day_decides_between_two_records_of_one_person():
    s = scope_of()
    assert s.linker.match_claim(rec("Alex Cameback", said="2017-05-01")) == "us:H3"
    assert s.linker.match_claim(rec("Alex Cameback", said="2021-08-05")) == "usst:3"      # governor then, though the House seat ended under three years before


def test_the_list_is_read_from_the_config_file_and_the_roster_from_the_ledger(tmp_path):
    common.write_jsonl(tmp_path / "ledger" / "people" / "us-federal.jsonl", ROSTER[:1])
    cfg = tmp_path / "claimants.yml"
    cfg.write_text("parties:\n  - Invented Party\npeople:\n  - Robin Candidate\nempty:\n", encoding="utf-8")
    s = Scope.load(tmp_path / "ledger", cfg)
    assert s.keep(rec("Jose Alvarez")) and s.keep(rec("Invented Party")) and s.keep(rec("Robin Candidate")) and not s.keep(rec("Pat Private"))
    assert not Scope.load(tmp_path / "nothing-here", tmp_path / "missing.yml").keep(rec("Jose Alvarez"))     # no roster, no list: nothing is kept


def test_merge_never_stores_a_claimant_outside_the_scope(tmp_path):
    records = [rec("Jose Alvarez", 1), rec("Pat Private", 2), rec("Facebook posts", 3), rec("Invented Party", 4), rec("", 5), rec("Robin Statehouse", 6)]
    stats = fc.merge(records, "feed", tmp_path, complete=False, scope=scope_of())
    held = sorted(r["speaker"] for r in ledger_store.load_claims(tmp_path).values())
    assert held == ["Invented Party", "Jose Alvarez"] and stats["claimant_outside_scope"] == 4 and stats["new"] == 2
    stored = "".join(f.read_text(encoding="utf-8") for f in tmp_path.rglob("*") if f.is_file())
    assert "Pat Private" not in stored and "Robin Statehouse" not in stored


def test_the_real_list_parses_and_the_scheduled_run_always_applies_a_scope():
    s = Scope.load()
    assert s.keep(rec("Labour Party", country="UK")) and s.keep(rec("The White House")) and not s.keep(rec("Facebook posts"))
    # a Cabinet member is kept because the roster has him, not because the list names him; his father's name is not his
    assert s.keep(rec("Hillary Clinton")) and s.listed_as("Hillary Clinton") and s.listed_as("Robert F. Kennedy Jr.") == ""
    assert s.listed_as("Former Secretary of State Hillary Clinton") == "Hillary Clinton" and s.keep(rec("Health and Human Services Secretary Robert F. Kennedy Jr."))
    assert s.keep(rec("Robert F. Kennedy Jr.")) and s.keep(rec("RFK Jr.")) and not s.keep(rec("Robert F. Kennedy"))
    assert fc.parse_args([]).all_claimants is False


def test_a_withdrawn_record_is_left_out_of_the_published_data(tmp_path, monkeypatch):
    import build
    import ledger as ledger_store
    def rec(n):
        return schema.claim(text=f"Invented claim {n} about invented things", speaker="Invented Party", rating_label="False", checker="Invented Checker",
                            url=f"https://checker.invented.example/{n}", reviewed_on="2026-03-01", country="US")
    recs = [rec(1), rec(2)]
    ledger_store.upsert_claims(recs, "feed", root=tmp_path / "ledger")
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "withdrawn.yml").write_text(f"{recs[0]['id']}: Entered by mistake.\n", encoding="utf-8")
    monkeypatch.setattr(build.common, "CONFIG", cfg)
    b = build.Build.__new__(build.Build)
    b.notes = []
    left = b._not_withdrawn(ledger_store.load_claims(tmp_path / "ledger"), "fact-check")
    assert list(left) == [recs[1]["id"]] and "withdrawn" in b.notes[0]


def test_a_withdrawn_fact_check_leaves_the_search_index_and_is_never_offered_as_evidence(tmp_path, monkeypatch):
    """24 December 2026: the first withdrawal stopped the site from being published, because its row stayed in the matcher's index."""
    import build
    import embed
    import ledger as ledger_store
    import match
    monkeypatch.setenv("PL_FAKE_EMBED", "1")
    ledger = tmp_path / "ledger"
    recs = [schema.claim(text=t, speaker="Invented Party", rating_label="False", checker="Invented Checker", url=f"https://checker.invented.example/{i}",
                         reviewed_on=d, country="US") for i, (t, d) in enumerate((("Invented bridges are the longest in the invented world", "2026-03-01"),
                                                                                    ("Invented schools have twice the invented pupils", "2026-02-01"),
                                                                                    ("Invented trains are always late", "2025-02-01")))]
    ledger_store.upsert_claims(recs, "feed", root=ledger)
    embed.build_index(ledger)
    cfg = tmp_path / "config"
    cfg.mkdir()
    monkeypatch.setattr(build.common, "CONFIG", cfg)

    def published():
        b = build.Build.__new__(build.Build)
        b.ledger, b.files, b.copies, b.notes = ledger, {}, {}, []
        b._search()
        rows = [r for k, v in b.files.items() if k[7:11].isdigit() for r in v["rows"]] + [r for k, v in b.copies.items() if k.endswith(".json") and k[7:11].isdigit() for r in json.loads(v)["rows"]]
        index = b.files.get("search/index.json") or json.loads(b.copies["search/index.json"])
        assert {y["year"]: y["n"] * index["dim"] for y in index["years"]} == {int(k[7:11]): len(v) for k, v in b.copies.items() if k.endswith(".bin")}
        assert not set(b.files) & set(b.copies)
        return {r[0] for r in rows}
    everything = {r["id"] for r in recs}
    assert published() == everything
    (cfg / "withdrawn.yml").write_text(f"{recs[0]['id']}: Names the wrong person.\n", encoding="utf-8")
    assert published() == everything - {recs[0]["id"]}
    found = match.candidates([r["text"] for r in recs], floor=0.9, index=match.load(ledger, fresh=True))
    assert [[c["claim_id"] for c in x] for x in found] == [[], [recs[1]["id"]], [recs[2]["id"]]]                    # and the vectors still belong to their rows
    (cfg / "withdrawn.yml").write_text(f"{recs[2]['id']}: The only one of its year.\n", encoding="utf-8")
    assert published() == everything - {recs[2]["id"]}

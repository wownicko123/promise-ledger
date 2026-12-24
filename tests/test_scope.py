"""Whose fact-checks the ledger keeps (pipeline/scope.py). Every name here is invented."""
import common
import factchecks as fc
import ledger as ledger_store
import schema
from scope import Scope

ROSTER = [
    {"id": "us:S1", "name": "José Álvarez", "aliases": ["Joe Alvarez"], "country": "US", "level": "national", "body": "US Senate", "area": "TX", "roles": []},
    {"id": "uk:9", "name": "Lord Invented", "aliases": ["David Invented"], "country": "UK", "level": "national", "body": "House of Lords", "area": "", "roles": []},
]
LISTED = ["Invented Party", "The Invented Office", "Robin Candidate Jr."]


def test_office_holders_parties_and_listed_figures_are_kept():
    s = Scope(ROSTER, LISTED)
    for name in ("José Álvarez", "Sen. Jose Alvarez", "Joe Alvarez", "Lord Invented", "invented party", "The Invented Party",
                 "Invented Office", "Robin Candidate Jr.", "Robin Candidate"):
        assert s.keep(name), name


def test_viral_posts_accounts_and_private_people_are_left_out():
    s = Scope(ROSTER, LISTED)
    for name in ("", None, "Facebook posts", "Viral image", "Social media users", "Pat Private", "@patprivate", "Alvarez", "Invented", "Bloggers", 7):
        assert not s.keep(name), name


def test_the_list_is_read_from_the_config_file_and_the_roster_from_the_ledger(tmp_path):
    common.write_jsonl(tmp_path / "ledger" / "people" / "us-federal.jsonl", ROSTER[:1])
    cfg = tmp_path / "claimants.yml"
    cfg.write_text("parties:\n  - Invented Party\npeople:\n  - Robin Candidate\nempty:\n", encoding="utf-8")
    s = Scope.load(tmp_path / "ledger", cfg)
    assert s.keep("Jose Alvarez") and s.keep("Invented Party") and s.keep("Robin Candidate") and not s.keep("Pat Private")
    assert not Scope.load(tmp_path / "nothing-here", tmp_path / "missing.yml").keep("Jose Alvarez")     # no roster, no list: nothing is kept


def test_merge_never_stores_a_claimant_outside_the_scope(tmp_path):
    def rec(n, speaker):
        return schema.claim(text=f"Invented claim {n} about invented things", speaker=speaker, rating_label="False", checker="Invented Checker",
                            url=f"https://checker.invented.example/{n}", reviewed_on="2026-03-01", country="US")
    records = [rec(1, "Jose Alvarez"), rec(2, "Pat Private"), rec(3, "Facebook posts"), rec(4, "Invented Party"), rec(5, "")]
    stats = fc.merge(records, "feed", tmp_path, complete=False, scope=Scope(ROSTER, LISTED))
    held = sorted(r["speaker"] for r in ledger_store.load_claims(tmp_path).values())
    assert held == ["Invented Party", "Jose Alvarez"] and stats["claimant_outside_scope"] == 3 and stats["new"] == 2
    assert "Pat Private" not in "".join(f.read_text(encoding="utf-8") for f in tmp_path.rglob("*") if f.is_file())


def test_the_real_list_parses_and_the_scheduled_run_always_applies_a_scope():
    s = Scope.load()
    assert s.keep("Labour Party") and s.keep("The White House") and not s.keep("Facebook posts")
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

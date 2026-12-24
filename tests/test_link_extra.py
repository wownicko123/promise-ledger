"""Linker rules added after the first trial against the real roster: peers and governors."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

from common import name_key  # noqa: E402
from link import Linker  # noqa: E402


def person(pid, name, body, level="national", country="US", area="", aliases=(), roles=None):
    return {"id": pid, "name": name, "country": country, "level": level, "body": body, "area": area,
            "aliases": list(aliases), "roles": roles or [{"body": body, "start": "2019-01-01", "end": ""}]}


def test_a_peer_keeps_the_title_as_part_of_the_name():
    assert name_key("Lord Frost") == "lord frost"
    assert name_key("The Rt Hon Baroness Example") == "baroness example"
    assert name_key("Sen. Alvarez") == "alvarez"          # other titles still leave a bare surname, which never links
    assert name_key("Sir Keir Starmer") == "keir starmer"
    lk = Linker([person("uk:1", "Lord Invented", "House of Lords", country="UK", aliases=["David Invented"])], aliases={})
    assert lk.match("Lord Invented", "UK") == "uk:1"
    assert lk.match("Invented", "UK") is None
    assert lk.match("Baroness Invented", "UK") is None    # a different title is a different person


def test_two_peers_with_one_title_are_left_unlinked():
    lk = Linker([person("uk:1", "Baroness Invented", "House of Lords", country="UK"),
                 person("uk:2", "Baroness Invented", "House of Lords", country="UK")], aliases={})
    assert lk.match("Baroness Invented", "UK") is None


def test_a_governor_with_a_name_nobody_shares_links_without_a_state():
    gov = person("usst:g1", "Pat Invented", "Governor", level="state", area="MN")
    lk = Linker([gov], aliases={})
    assert lk.match("Pat Invented", "US") == "usst:g1"
    assert lk.match("Pat Invented", "US", "MN") == "usst:g1"
    assert lk.match("Pat Invented", "US", "TX") is None    # a different state is named: not this governor
    assert lk.match("Pat Invented", "UK") is None


def test_a_governor_sharing_a_name_with_a_legislator_still_needs_the_state():
    gov = person("usst:g1", "Pat Invented", "Governor", level="state", area="MN")
    leg = person("usst:l1", "Pat Invented", "Ohio House", level="state", area="OH")
    lk = Linker([gov, leg], aliases={})
    assert lk.match("Pat Invented", "US") is None
    assert lk.match("Pat Invented", "US", "MN") == "usst:g1"


def test_an_ordinary_state_legislator_still_needs_the_state():
    lk = Linker([person("usst:l1", "Sam Invented", "Texas House", level="state", area="TX")], aliases={})
    assert lk.match("Sam Invented", "US") is None
    assert lk.match("Sam Invented", "US", "TX") == "usst:l1"


def test_a_former_congressman_now_governor_links_to_the_role_held_at_the_time():
    house = person("us:D1", "Ron Invented", "US House", area="FL", roles=[{"body": "US House", "start": "2013-01-03", "end": "2018-09-10"}])
    gov = person("usst:g2", "Ron Invented", "Governor", level="state", area="FL", roles=[{"body": "Governor", "start": "2019-01-08", "end": ""}])
    lk = Linker([house, gov], aliases={})
    assert lk.match("Ron Invented", "US", on="2024-05-01") == "usst:g2"
    assert lk.match("Ron Invented", "US", on="2015-05-01") == "us:D1"


# ---------------------------------------------------------------- ledger rules added during integration

def _claim(label, url="https://example.org/check-1", text="Invented claim about invented things"):
    import schema
    return schema.claim(text=text, speaker="Invented Speaker", rating_label=label, checker="Example Check", url=url, country="US", via="t")


def test_a_fetch_without_a_label_never_wipes_the_rating_on_record(tmp_path):
    import ledger
    ledger.upsert_claims([_claim("False")], via="t", root=tmp_path)
    ledger.upsert_claims([_claim("")], via="t", root=tmp_path)
    rec = next(iter(ledger.load_claims(tmp_path).values()))
    assert (rec["rating"], rec["rating_label"]) == ("false", "False")


def test_remap_follows_an_edit_to_the_label_map_and_leaves_the_wording_alone(tmp_path, monkeypatch):
    import ledger
    import schema
    ledger.upsert_claims([_claim("False")], via="t", root=tmp_path)
    monkeypatch.setattr(schema, "norm_rating", lambda label: "mostly-false" if label == "False" else "unrated")
    assert ledger.remap_labels(tmp_path)["claims_remapped"] == 1
    rec = next(iter(ledger.load_claims(tmp_path).values()))
    assert (rec["rating"], rec["rating_label"]) == ("mostly-false", "False")
    assert ledger.remap_labels(tmp_path)["claims_remapped"] == 0


# ---- generational suffixes, namesakes elsewhere, and the never-link switch (review findings 1 and 2)

def test_a_son_is_never_linked_to_his_father():
    father = person("us:P9", "Dale Invented", "President")
    lk = Linker([father], aliases={})
    assert lk.match("Dale Invented", "US") == "us:P9"
    for printed in ("Dale Invented Jr.", "Dale Invented, Jr", "Dale Invented Junior", "Dale Invented III", "Dale Invented Jr. (R)"):
        assert lk.match(printed, "US") is None, printed
        assert lk.match(printed, "UK") is None, printed


def test_a_roster_junior_matches_his_own_suffix_and_a_bare_name_only_when_no_plain_namesake_exists():
    junior = person("us:S7", "Bo Invented", "US Senate", area="PA", aliases=["Robert Invented Jr."])
    lk = Linker([junior], aliases={})
    assert lk.match("Robert Invented Jr.", "US") == "us:S7"
    assert lk.match("Bo Invented Jr.", "US") == "us:S7"            # the roster calls him Jr. under another of his names
    assert lk.match("Bo Invented", "US") == "us:S7"
    assert lk.match("Robert Invented", "US") == "us:S7"            # nobody is plain "Robert Invented"
    assert lk.match("Robert Invented Sr.", "US") is None
    senior = person("us:H7", "Robert Invented", "US House", area="PA")
    both = Linker([junior, senior], aliases={})
    assert both.match("Robert Invented Jr.", "US") == "us:S7"
    assert both.match("Robert Invented", "US") == "us:H7"


def test_a_national_name_is_not_linked_when_the_record_names_another_state():
    rep = person("us:H8", "Mel Invented", "US House", area="AL")
    lk = Linker([rep], aliases={})
    assert lk.match("Mel Invented", "US") == "us:H8"
    assert lk.match("Mel Invented", "US", "AL") == "us:H8"
    assert lk.match("Mel Invented", "US", "MI") is None            # a Michigan namesake is not the Alabama member


def test_a_president_is_linked_whatever_state_the_record_names_and_whoever_shares_the_name():
    pres = person("us:P8", "Lee Invented", "President")
    namesake = person("usst:hi1", "Lee Invented", "Hawaii House", level="state", area="HI")
    lk = Linker([pres, namesake], aliases={})
    assert lk.match("Lee Invented", "US") == "us:P8"
    assert lk.match("Lee Invented", "US", "FL") == "us:P8"


def test_a_name_set_to_nothing_in_the_aliases_is_never_linked():
    rep = person("us:H8", "Mel Invented", "US House", area="AL")
    lk = Linker([rep], aliases={"Mel Invented": None})
    assert lk.match("Mel Invented", "US") is None and lk.match("Rep. Mel Invented", "US", "AL") is None
    assert Linker([rep], aliases={"Mel Invented Jr.": None}).match("Mel Invented", "US") == "us:H8"   # the switch is exact about suffixes


def test_a_malformed_date_does_not_stop_the_linker():
    rep = person("us:H8", "Mel Invented", "US House", area="AL")
    assert Linker([rep], aliases={}).match("Mel Invented", "US", on="not a date") == "us:H8"


# ---- "still listed" stamps (review finding 14): a day on which nothing changed must not rewrite the ledger

def test_an_unchanged_record_is_restamped_about_monthly_and_a_changed_one_at_once(tmp_path, monkeypatch):
    import datetime as dt
    import ledger as ledger_store
    import schema

    def claim(n, rating="False"):
        return schema.claim(text=f"Invented claim {n} about invented things", speaker="Invented Speaker", rating_label=rating,
                            checker="Invented Checker", url=f"https://checker.invented.example/{n}", reviewed_on="2026-03-01", country="UK")
    day = {"now": dt.date(2026, 6, 1)}
    for mod in (ledger_store, schema):
        monkeypatch.setattr(mod, "today", lambda: day["now"].isoformat())
    ledger_store.upsert_claims([claim(n) for n in range(40)], "one", root=tmp_path)
    first = (tmp_path / "claims" / "2026.jsonl").read_bytes()
    day["now"] = dt.date(2026, 6, 2)
    ledger_store.upsert_claims([claim(n) for n in range(40)], "one", root=tmp_path)
    assert (tmp_path / "claims" / "2026.jsonl").read_bytes() == first              # next day, nothing changed: not one byte differs
    ledger_store.upsert_claims([claim(0, "True")] + [claim(n) for n in range(1, 40)], "one", root=tmp_path)
    rows = ledger_store.load_claims(tmp_path)
    changed = [r for r in rows.values() if r["last_seen"] == "2026-06-02"]
    assert len(changed) == 1 and changed[0]["rating_label"] == "True"              # the changed record is stamped at once
    day["now"] = dt.date(2026, 6, 1) + dt.timedelta(days=ledger_store.STAMP_DAYS + 14)
    ledger_store.upsert_claims([claim(0, "True")] + [claim(n) for n in range(1, 40)], "one", root=tmp_path)
    assert all(r["last_seen"] == day["now"].isoformat() for r in ledger_store.load_claims(tmp_path).values())   # by then every record has been re-stamped


def test_a_sitting_senator_is_linked_although_a_state_legislator_elsewhere_shares_the_name():
    senator = person("us:S8", "Tam Invented", "US Senate", area="SC", roles=[{"body": "US Senate", "start": "2013-01-02", "end": ""}])
    mayor = person("usst:pa1", "Tam Invented", "Mayor", level="local", area="PA", roles=[{"body": "Mayor", "start": "2014-01-01", "end": ""}])
    lk = Linker([senator, mayor], aliases={}, claim_links={}, checkers=[])
    assert lk.match("Tam Invented", "US", on="2023-05-22") == "us:S8"
    assert lk.match("Tam Invented", "US", "PA", on="2023-05-22") is None                       # the record names the mayor's state
    assert lk.match("Tam Invented", "US", on="2011-05-22") is None                             # before the Senate: the name alone cannot say who
    member = dict(senator, id="us:H8", body="US House", roles=[{"body": "US House", "start": "2013-01-02", "end": ""}])
    assert Linker([member, mayor], aliases={}, claim_links={}, checkers=[]).match("Tam Invented", "US", on="2023-05-22") is None   # not for the House


# ---- the US Cabinet: national office with no seat and no state

def test_a_cabinet_member_in_office_is_linked_although_a_state_legislator_shares_the_name():
    secretary = person("us:cab-tam-invented", "Tam Invented", "US Cabinet", roles=[{"body": "US Cabinet", "title": "Secretary of Examples", "start": "2017-01-20", "end": "2019-01-02"}])
    member = person("usst:wv1", "Tam Invented", "West Virginia House of Delegates", level="state", area="WV", roles=[{"body": "West Virginia House of Delegates", "start": "", "end": "2022-12-01"}])
    lk = Linker([secretary, member], aliases={}, claim_links={}, checkers=[])
    assert lk.match("Tam Invented", "US", on="2018-05-22") == "us:cab-tam-invented"
    assert lk.match("Tam Invented", "US", "WV", on="2018-05-22") is None                       # the record names the legislator's state
    assert lk.match("Tam Invented", "US", "TX", on="2018-05-22") == "us:cab-tam-invented"      # any other state is no bar: a Cabinet member has none
    assert lk.match("Tam Invented", "US", on="2021-05-22") is None                             # out of office: the name alone cannot say who
    assert Linker([secretary], aliases={}, claim_links={}, checkers=[]).match("Tam Invented", "US", on="2021-05-22") == "us:cab-tam-invented"


def test_a_one_word_name_is_matched_only_with_the_suffix_the_roster_gives_it():
    junior = person("us:cab-dale-r-invented-jr", "Dale R. Invented Jr.", "US Cabinet", aliases=["DRI Jr.", "DRI"])
    lk = Linker([junior], aliases={}, claim_links={}, checkers=[])
    assert lk.match("DRI Jr.", "US") == lk.match("DRI, Jr", "US") == junior["id"]
    for printed in ("DRI III", "DRI Sr.", "Invented Jr."):
        assert lk.match(printed, "US") is None, printed
    bare = Linker([person("us:X1", "Dale Invented", "US Senate", area="TX", aliases=["DRI"])], aliases={}, claim_links={}, checkers=[])
    assert bare.match("DRI", "US") is None and "dri" not in bare.index                         # one word with no suffix is still never indexed


def test_a_son_s_bare_name_can_be_switched_off_while_his_full_name_links():
    junior = person("us:cab-dale-r-invented-jr", "Dale R. Invented Jr.", "US Cabinet")
    assert Linker([junior], aliases={}).match("Dale R. Invented", "US") == junior["id"]        # the usual rule: nobody in the roster is plain
    lk = Linker([junior], aliases={"Dale R. Invented": None})                                  # but his father is known outside it
    assert lk.match("Dale R. Invented", "US") is None and not lk.national_namesake("Dale R. Invented", "US")
    assert lk.match("Dale R. Invented Jr.", "US") == junior["id"]


def test_an_office_in_front_of_the_name_is_no_bar():
    secretary = person("us:cab-dale-invented-jr", "Dale Invented Jr.", "US Cabinet")
    minister = person("uk:7", "Terry Invented", "House of Commons", country="UK", area="England")
    pres = person("us:P8", "Lee Invented", "President")
    lk = Linker([secretary, minister, pres], aliases={}, claim_links={}, checkers=[])
    for office in ("Defense Secretary", "US Defence Secretary", "U.S. Secretary of Defense", "Secretary of State", "Former Secretary of the Treasury", "Acting Attorney General",
                   "then-Attorney General", "HHS Secretary", "Health and Human Services Secretary", "Secretary of Health and Human Services", "The US Health Secretary", "EPA Administrator",
                   "White House chief of staff", "U.S. Trade Representative", "U.N. Ambassador", "US Ambassador to the UN", "Director of National Intelligence", "Secretary", "former"):
        assert lk.match(f"{office} Dale Invented Jr.", "US") == secretary["id"], office
        assert lk.match(f"{office} Dale Invented Sr.", "US") is None, office                   # the suffix still has to agree
    for office in ("Health Secretary", "Shadow Health Secretary", "The Foreign Secretary", "UK Home Secretary", "Work and Pensions Secretary", "former Health and Social Care Secretary"):
        assert lk.match(f"{office} Terry Invented", "UK") == "uk:7", office
    assert lk.match("Former President Lee Invented", "US") == lk.match("then-President Lee Invented", "UK") == "us:P8"
    for printed in ("Press Secretary Dale Invented Jr.", "Defense lawyer Dale Invented Jr.", "Assistant Secretary of State Dale Invented Jr.", "Florida Attorney General Dale Invented Jr.",
                    "The Defense Secretary", "Secretary of State", "Attorney General", "Former", "Former Dale", "Health Secretary Invented"):
        assert lk.match(printed, "US") is None and lk.match(printed, "UK") is None, printed

"""Tie the name a fact-checker or tracker printed to a person in the roster.

This is deliberately cautious. A wrong link would put someone else's words on a politician's page,
so a name is linked only when the roster leaves no real doubt who is meant. Anything else stays
unlinked: the record is still in the ledger under the name as printed, it just has no profile.

Rules, in order:
  1. `config/aliases.yml` decides outright (a hand-checked list: "Joe Biden" is us:B000444).
     A name set to nothing there (`Mike Rogers:` or `Mike Rogers: null`) is never linked: that is
     how a known namesake outside the roster is switched off.
  2. The whole name must match a roster name or one of its recorded alternatives, ignoring case,
     accents, titles and a Cabinet or ministerial office in front ("Defense Secretary"). Surnames
     alone never match. "Jr.", "Sr.", "II" and the like must agree: "Donald Trump Jr." is never
     "Donald Trump". A bare name may match a roster "X Jr." only when nobody in the roster is plain
     "X". ("Robert F. Kennedy" is switched off by rule 1: without the "Jr." it could be the father.
     "RFK Jr." is one word, but the "Jr." makes it safe to match.)
  3. One candidate in the record's own country at national level: linked, unless someone else in
     that country's roster shares the name and sits in a different state or nation (then nobody
     can tell from the name alone who is meant), or the record names a state that is not theirs.
     A US senator or Cabinet member in office on the day is linked all the same when the namesakes are
     only state legislators or mayors: every fact-checker on the list covers national politics.
     A national candidate in the other country is linked only if they held executive office
     (President, Vice President, Prime Minister), because fact-checkers do check foreign leaders,
     or if the fact-checker is listed as covering that country too (`also_covers` in checkers.yml:
     the BBC writes about Congress; no US fact-checker is assumed to mean a UK backbencher).
  4. A state, devolved or local candidate is linked only when the record names the same state or
     nation, since thousands of legislators share names with other people. The one exception is a
     state governor whose name nobody else in the roster shares: governors are checked nationally,
     usually with no state named.
  5. Among several, someone in national office or a governor on the very day is preferred to people
     whose time in office only came close: in 2021 "Ron DeSantis" is the governor, not the former
     congressman the roster lists separately.
  6. Two or more candidates that these rules cannot separate: not linked.

For a fact-check, match_claim() applies two more things first: `config/claim_links.yml`, where a single
record is tied to a person (or to nobody) by hand after reading it, and the fact-checker's own patch
(`area` in checkers.yml: FactCheckNI means the Assembly member, The Ferret the MSP).

What these rules cannot see: a candidate, commentator or private person who is not in the roster
and shares a full name with someone who is. Rule 1's switch-off is the remedy once one is noticed.
"""
from __future__ import annotations

import re
from collections import defaultdict

import yaml

from common import CONFIG, gen_suffix, name_key

NATIONAL_OFFICES = ("US Senate", "US Cabinet")       # well enough known that a namesake in a state house does not make the name unclear

EXECUTIVE_BODIES = {"President", "Vice President"}
EXECUTIVE_TITLES = {"Prime Minister"}


def _is_executive(p: dict) -> bool:
    if p.get("body") in EXECUTIVE_BODIES:
        return True
    return any(r.get("body") in EXECUTIVE_BODIES or r.get("title") in EXECUTIVE_TITLES for r in p.get("roles", []))


def _is_governor(p: dict) -> bool:
    return p.get("body") == "Governor" or any(r.get("body") == "Governor" for r in p.get("roles", []))


def _active(p: dict, on: str, slack_years: int = 3) -> bool:
    """True if the person held a role within a few years of the date (campaigns come before office)."""
    if not on or not on[:4].isdigit():
        return True
    y = int(on[:4])
    for r in p.get("roles", []):
        s = int((r.get("start") or "1900")[:4])
        e = int((r.get("end") or "2999")[:4])
        if s - slack_years <= y <= e + slack_years:
            return True
    return False


# An office printed in front of a name. common.name_key() drops short titles (Sen., President, Secretary); these are the longer
# ones used for US Cabinet members and UK ministers: "Defense Secretary …", "US Secretary of State …", "former Attorney General …".
# Only these exact offices are dropped. "Press secretary …" or "defense lawyer …" is somebody else, and stays unmatched.
_OFFICE = re.compile(
    r"^(?:the )?(?:(?:former|then|acting|shadow|u\.?s\.?|uk|british)[ -])*"
    r"(?:(?:state|treasury|defen[cs]e|war|interior|agriculture|commerce|labou?r|health(?: and (?:human services|social care))?|hhs|housing(?: and urban development)?|hud|"
    r"transport(?:ation)?|energy|education|veterans affairs|va|homeland security|dhs|foreign|home|justice|business|trade|culture|environment|work and pensions) secretary"
    r"|secretary of (?:the )?(?:state|treasury|defen[cs]e|war|interior|agriculture|commerce|labou?r|health and human services|housing and urban development|"
    r"transportation|energy|education|veterans affairs|homeland security)"
    r"|attorney general|(?:epa|sba) administrator|(?:cia|omb|budget) director|director of national intelligence|white house chief of staff|trade representative"
    r"|u\.?n\.? ambassador|ambassador to the (?:united nations|u\.?n\.?)) (?=\S)", re.I)
_FORMER = re.compile(r"^(?:the )?(?:former|then)[ -](?=\S)", re.I)          # "former President …", "then-Sen. …"


def bare_name(name: str) -> str:
    """The name without an office in front of it, when the office is one of those above."""
    s = " ".join((name or "").split())
    return _FORMER.sub("", _OFFICE.sub("", s))


def _full(name: str) -> tuple[str, str]:
    """(comparison key, generational suffix): the two things that must both agree."""
    name = bare_name(name)
    return name_key(name), gen_suffix(name)


def _covers(role: dict, on: str) -> bool:
    """True if a dated role includes the day. An open start or end counts as open."""
    return (role.get("start") or "0000") <= on <= (role.get("end") or "9999")


def _serving(p: dict, on: str, body: str = "") -> bool:
    """True if the person held a role (in this body, when one is named) on the very day."""
    if len(on or "") < 10 or not on[:4].isdigit():
        return False
    return any(_covers(r, on) and (not body or r.get("body") == body) for r in p.get("roles", []))


def _read(name: str) -> dict:
    f = CONFIG / name
    data = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
    return data


class Linker:
    def __init__(self, people: list[dict], aliases: dict[str, str] | None = None,
                 claim_links: dict | None = None, checkers: list | None = None):
        self.by_id = {p["id"]: p for p in people}
        self.index: dict[str, list[dict]] = defaultdict(list)
        self.suffixes: dict[tuple[str, str], set[str]] = defaultdict(set)     # (key, person id) -> suffixes the roster gives that form
        self.generation: dict[str, set[str]] = defaultdict(set)               # person id -> "jr", "sr"... from any of their names
        for p in people:
            keys = set()
            for n in [p.get("name", "")] + list(p.get("aliases", []) or []):
                k, g = _full(n)
                keys.add(k)
                self.suffixes[(k, p["id"])].add(g)
                if g:
                    self.generation[p["id"]].add(g)
            for k in keys:
                # never index a single word, unless it carries a suffix ("RFK Jr."): people.py lets only hand-typed ones through
                if len(k.split()) >= 2 or any(self.suffixes[(k, p["id"])]):
                    self.index[k].append(p)
        if aliases is None:
            f = CONFIG / "aliases.yml"
            aliases = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
        # an alias only counts if the id it points to is really in the roster; a name set to nothing is never linked
        self.aliases = {_full(k): v for k, v in (aliases or {}).items() if v in self.by_id}
        self.never = {_full(k) for k, v in (aliases or {}).items() if v is None or v == ""}
        self.ambiguous: dict[str, int] = defaultdict(int)
        # records tied to a person, or to nobody, by hand: {"c_…": "us:…"} or {"c_…": None}
        links = _read("claim_links.yml") if claim_links is None else claim_links
        self.claim_links = {str(k): v for k, v in (links if isinstance(links, dict) else {}).items() if v is None or v in self.by_id}
        # what each fact-checker covers besides its own country's national politics
        listed = _read("checkers.yml") if checkers is None else checkers
        listed = listed.get("checkers") if isinstance(listed, dict) else listed
        self.checker_country = {c.get("name"): c.get("country") for c in listed or [] if isinstance(c, dict)}
        self.reach = {c.get("name"): (tuple(c.get("also_covers") or ()), c.get("area") or "") for c in listed or [] if isinstance(c, dict)}

    def match_claim(self, rec: dict) -> str | None:
        """Who made a fact-checked claim, or None. Used by the build and by scope.py, so both always agree."""
        if rec.get("id") in self.claim_links:
            return self.claim_links[rec["id"]]
        also, patch = self.reach.get(rec.get("checker"), ((), ""))
        on = rec.get("said_on") or rec.get("reviewed_on") or ""
        speaker, country, area = rec.get("speaker", ""), rec.get("country", ""), rec.get("area", "") or ""
        found = self.match(speaker, country, area, on, also)
        if found or area or not patch:
            return found
        # the checker's own patch only ever finds devolved or state politicians: it never overrules a national namesake
        near = self.match(speaker, country, patch, on)
        return near if near and self.by_id[near].get("level") != "national" else None

    def national_namesake(self, speaker: str, country: str, also: tuple = ()) -> bool:
        """True when the name is that of someone in national office in this country, even if it is not clear who is meant."""
        k, gen = _full(speaker)
        if len(k.split()) < 2 or (k, gen) in self.never:
            return False
        return any(p.get("level") == "national" and p.get("country") in (country, *also)
                   and (gen in self.generation[p["id"]] if gen else True) for p in self.index.get(k, []))

    def _unclear(self, k: str) -> None:
        self.ambiguous[k] += 1

    def match(self, speaker: str, country: str = "", area: str = "", on: str = "", also: tuple = ()) -> str | None:
        k, gen = _full(speaker)
        if not k or (k, gen) in self.never:
            return None
        if (k, gen) in self.aliases:
            return self.aliases[(k, gen)]
        if len(k.split()) < 2 and not gen:
            return None
        cands = {p["id"]: p for p in self.index.get(k, [])}
        if not cands:
            return None
        # "Jr." and the like must agree. A bare name may fall back to a roster "X Jr." only when no plain "X" exists.
        # A printed "Jr." must be one the roster gives that person under any of their names ("Bob Casey Jr." is
        # Robert P. Casey, Jr.). A bare name prefers people the roster also lists bare under that form.
        if gen:
            same = [p for p in cands.values() if gen in self.generation[p["id"]]]
        else:
            same = [p for p in cands.values() if "" in self.suffixes[(k, p["id"])]] or list(cands.values())
        if not same:
            return None
        cands = same
        active = [p for p in cands if _active(p, on)]
        if active:                                # namesakes from another era are set aside by the date
            cands = active
        serving = [p for p in cands if _serving(p, on)]
        if len(serving) == 1 and serving[0].get("country") == country \
                and (serving[0].get("level") == "national" or _serving(serving[0], on, "Governor")):
            cands = serving                       # the one in national office, or the governor, on the very day

        nat_home = [p for p in cands if p.get("level") == "national" and p.get("country") == country]
        nat_away = [p for p in cands if p.get("level") == "national" and p.get("country") != country
                    and (_is_executive(p) or p.get("country") in also)]
        local = [p for p in cands if p.get("level") != "national" and area and p.get("area") == area
                 and (not country or p.get("country") == country)]

        if area and len(local) == 1 and not nat_home:
            return local[0]["id"]
        if len(nat_home) == 1:
            nat = nat_home[0]
            # a same-named state politician in the named state makes it unclear who is meant
            if area and local and nat.get("area") != area:
                self._unclear(k)
                return None
            # the record names a state, and it is not this person's (heads of government are checked everywhere)
            if area and nat.get("area") and nat["area"] != area and not _is_executive(nat):
                self._unclear(k)
                return None
            # someone else in this country's roster has the same name and sits somewhere else: the name alone cannot say who
            if not _is_executive(nat) and not any(_serving(nat, on, body) for body in NATIONAL_OFFICES) and any(
                    o["id"] != nat["id"] and o.get("country") == country and (o.get("area") or "") != (nat.get("area") or "")
                    and not (area and o.get("area") != area) for o in cands):
                self._unclear(k)
                return None
            return nat["id"]
        if not nat_home and len(nat_away) == 1 and not local:
            return nat_away[0]["id"]
        if not nat_home and not nat_away and len(cands) == 1 and _is_governor(cands[0]) \
                and cands[0].get("country") == country and (not area or cands[0].get("area") == area):
            return cands[0]["id"]
        if len(cands) > 1 or nat_home:
            self._unclear(k)
        return None

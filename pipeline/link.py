"""Tie the name a fact-checker or tracker printed to a person in the roster.

This is deliberately cautious. A wrong link would put someone else's words on a politician's page,
so a name is linked only when the roster leaves no real doubt who is meant. Anything else stays
unlinked: the record is still in the ledger under the name as printed, it just has no profile.

Rules, in order:
  1. `config/aliases.yml` decides outright (a hand-checked list: "Joe Biden" is us:B000444).
     A name set to nothing there (`Mike Rogers:` or `Mike Rogers: null`) is never linked: that is
     how a known namesake outside the roster is switched off.
  2. The whole name must match a roster name or one of its recorded alternatives, ignoring case,
     accents and titles. Surnames alone never match. "Jr.", "Sr.", "II" and the like must agree:
     "Donald Trump Jr." is never "Donald Trump". A bare name may match a roster "X Jr." only when
     nobody in the roster is plain "X".
  3. One candidate in the record's own country at national level: linked, unless someone else in
     that country's roster shares the name and sits in a different state or nation (then nobody
     can tell from the name alone who is meant), or the record names a state that is not theirs.
     A national candidate in the other country is linked only if they held executive office
     (President, Vice President, Prime Minister), because fact-checkers do check foreign leaders.
  4. A state, devolved or local candidate is linked only when the record names the same state or
     nation, since thousands of legislators share names with other people. The one exception is a
     state governor whose name nobody else in the roster shares: governors are checked nationally,
     usually with no state named.
  5. Two or more candidates that these rules cannot separate: not linked.

What these rules cannot see: a candidate, commentator or private person who is not in the roster
and shares a full name with someone who is. Rule 1's switch-off is the remedy once one is noticed.
"""
from __future__ import annotations

from collections import defaultdict

import yaml

from common import CONFIG, gen_suffix, name_key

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


def _full(name: str) -> tuple[str, str]:
    """(comparison key, generational suffix): the two things that must both agree."""
    return name_key(name), gen_suffix(name)


class Linker:
    def __init__(self, people: list[dict], aliases: dict[str, str] | None = None):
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
                if len(k.split()) >= 2:          # never index a single word
                    self.index[k].append(p)
        if aliases is None:
            f = CONFIG / "aliases.yml"
            aliases = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
        # an alias only counts if the id it points to is really in the roster; a name set to nothing is never linked
        self.aliases = {_full(k): v for k, v in (aliases or {}).items() if v in self.by_id}
        self.never = {_full(k) for k, v in (aliases or {}).items() if v is None or v == ""}
        self.ambiguous: dict[str, int] = defaultdict(int)

    def _unclear(self, k: str) -> None:
        self.ambiguous[k] += 1

    def match(self, speaker: str, country: str = "", area: str = "", on: str = "") -> str | None:
        k, gen = _full(speaker)
        if not k or (k, gen) in self.never:
            return None
        if (k, gen) in self.aliases:
            return self.aliases[(k, gen)]
        if len(k.split()) < 2:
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

        nat_home = [p for p in cands if p.get("level") == "national" and p.get("country") == country]
        nat_away = [p for p in cands if p.get("level") == "national" and p.get("country") != country and _is_executive(p)]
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
            if not _is_executive(nat) and any(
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

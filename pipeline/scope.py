"""Whose words the ledger keeps.

The site is about politicians: people who hold or seek public office, their parties and their
governments. Fact-checkers also check viral posts, social media accounts and private people, and a
site that filed those under names would be building a record about people who never asked to be
public. So a fact-check is kept only when its claimant is

  1. a name listed in `config/claimants.yml`: parties, governments and offices, plus public
     figures outside the roster that the owner has added by hand;
  2. someone the linker ties to a person in the roster of office-holders (link.py); or
  3. the name of someone in national office in the country the fact-checker covers, when the linker
     cannot tell which of two namesakes is meant (both are politicians).

A name shared only with a state legislator, a mayor or a politician in the other country is NOT enough: that is
how a parent in an election advert, or a doctor in a viral video, would end up here under their own name. When
such a record really is the politician's, tie it to them by hand in `config/claim_links.yml` and it is kept.

Anything else is left out before it reaches the ledger: not stored, not published, not counted by name.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import yaml

import common
from common import CONFIG, LEDGER, name_key
from link import Linker, bare_name


def _plain(name: str) -> str:
    """A loose comparison form for organisation names: no accents, case, punctuation or leading "the"."""
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    s = re.sub(r"[^a-z0-9 ]+", " ", s.replace("&", " and "))
    return re.sub(r"^the ", "", re.sub(r"\s+", " ", s).strip())


class Scope:
    def __init__(self, people: list[dict], listed: list[str], linker: Linker | None = None):
        self.linker = linker or Linker(people)
        self.names: dict[str, str] = {}                       # comparison form -> the name as the list gives it
        for n in listed:
            if isinstance(n, str) and n.strip():
                self.names[_plain(n)] = n.strip()
                self.names.setdefault(_plain(re.sub(r"\([^)]*\)", " ", n)), n.strip())
        self.listed_people = {name_key(n): n.strip() for n in listed if isinstance(n, str) and len(name_key(n).split()) >= 2}

    @classmethod
    def load(cls, root: Path = LEDGER, config: Path | None = None) -> "Scope":
        people: list[dict] = []
        for f in sorted((Path(root) / "people").glob("*.jsonl")):
            people += common.read_jsonl(f)
        return cls(people, listed_claimants(config))

    def listed_as(self, speaker: str) -> str:
        """The list's own spelling of a listed party, government or public figure, or "" when it is not listed."""
        if not isinstance(speaker, str) or not speaker.strip():
            return ""
        bare = re.sub(r"\([^)]*\)", " ", speaker)            # "Democratic Unionist Party (DUP)"
        return self.names.get(_plain(speaker)) or self.names.get(_plain(bare)) or self.listed_people.get(name_key(bare_name(speaker))) or ""

    def keep(self, rec: dict) -> bool:
        """True when this fact-check record belongs in the ledger."""
        speaker = rec.get("speaker") if isinstance(rec, dict) else None
        if not isinstance(speaker, str) or not speaker.strip():
            return False
        if self.listed_as(speaker):
            return True
        if rec.get("id") in self.linker.claim_links:
            return self.linker.claim_links[rec["id"]] is not None
        if self.linker.match_claim(rec):
            return True
        also, _ = self.linker.reach.get(rec.get("checker"), ((), ""))
        return self.linker.national_namesake(speaker, rec.get("country", ""), also)


def listed_claimants(config: Path | None = None) -> list[str]:
    """Every name in config/claimants.yml, whatever group it is under."""
    f = Path(config) if config else CONFIG / "claimants.yml"
    data = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
    return [n for group in (data.values() if isinstance(data, dict) else []) for n in (group or [])]

"""Whose words the ledger keeps.

The site is about politicians: people who hold or seek public office, their parties and their
governments. Fact-checkers also check viral posts, social media accounts and private people, and a
site that filed those under names would be building a record about people who never asked to be
public. So a fact-check is kept only when its claimant is

  1. someone in the roster of office-holders (whether or not the linker could tell which of two
     namesakes was meant), or
  2. a name listed in `config/claimants.yml`: parties, governments and offices, plus public
     figures outside the roster that the owner has added by hand.

Anything else is left out before it reaches the ledger: not stored, not published, not counted.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import yaml

import common
from common import CONFIG, LEDGER, name_key


def _plain(name: str) -> str:
    """A loose comparison form for organisation names: no accents, case, punctuation or leading "the"."""
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    s = re.sub(r"[^a-z0-9 ]+", " ", s.replace("&", " and "))
    return re.sub(r"^the ", "", re.sub(r"\s+", " ", s).strip())


class Scope:
    def __init__(self, people: list[dict], listed: list[str]):
        self.people: set[str] = set()
        for p in people:
            for n in [p.get("name", "")] + list(p.get("aliases", []) or []):
                k = name_key(n)
                if len(k.split()) >= 2:              # a single word is never a person's whole name
                    self.people.add(k)
        self.listed = {_plain(n) for n in listed if isinstance(n, str) and _plain(n)}
        self.listed_people = {name_key(n) for n in listed if isinstance(n, str) and len(name_key(n).split()) >= 2}

    @classmethod
    def load(cls, root: Path = LEDGER, config: Path | None = None) -> "Scope":
        people: list[dict] = []
        for f in sorted((Path(root) / "people").glob("*.jsonl")):
            people += common.read_jsonl(f)
        f = Path(config) if config else CONFIG / "claimants.yml"
        data = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
        listed = [n for group in (data.values() if isinstance(data, dict) else []) for n in (group or [])]
        return cls(people, listed)

    def keep(self, speaker: str) -> bool:
        """True when a fact-check of this claimant belongs in the ledger."""
        if not isinstance(speaker, str) or not speaker.strip():
            return False
        if _plain(speaker) in self.listed:
            return True
        k = name_key(speaker)
        return len(k.split()) >= 2 and (k in self.people or k in self.listed_people)

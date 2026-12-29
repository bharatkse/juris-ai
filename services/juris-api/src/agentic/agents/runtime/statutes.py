"""
Statute references in a drafted document, checked against a curated list
(JA-125).

A draft written on a library miss has no source to check its law against,
so the statutes it names are checked against ``data/indian_statutes.json``
instead: a list of Indian Acts with their year, other names and, where
confirmed, their section range. The list is data, not part of any pattern
here, so adding an Act is a data change.

Two kinds of reference are read:

- "<Act>, <year>" (or "<Act> <year>"): the Act must be on the list with
  that year. A name that reads as a statute (it contains Act, Code,
  Sanhita or Adhiniyam) but isn't listed is unknown.
- "Section(s) N of the <Act>": when the Act is listed with a section
  range, every N must fall inside it. Without a year an unlisted name is
  not judged: "Section 5 of the Agreement" is the document's own clause.

check_statutes() returns the first problem found, naming the statute, or
None. It reads text only: the caller decides what a problem means.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

DATA_FILE = Path(__file__).parent / "data" / "indian_statutes.json"

# Words that make a capitalized name read as a statute's.
_STATUTE_WORDS = frozenset({"act", "code", "sanhita", "adhiniyam"})
# Lower-case words allowed inside a name ("Transfer of Property Act").
_CONNECTORS = frozenset({"of", "and", "&", "for", "on", "in", "relating", "to"})
# Capitalized words that may precede a name without being part of it: a
# sentence or heading start ("The Indian Contract Act", "Under the ...").
_LEADING_WORDS = frozenset(
    {
        "the",
        "this",
        "that",
        "under",
        "as",
        "per",
        "in",
        "by",
        "of",
        "and",
        "with",
        "pursuant",
        "to",
        "for",
        "subject",
        "see",
        "governed",
    }
)

_YEAR = re.compile(r"\b(1[6-9]\d\d|20\d\d)\b")
_SECTION = re.compile(
    r"\bsections?\s+"
    r"(?P<numbers>\d+[A-Za-z]{0,2}(?:\([^()\s]{1,6}\))*"
    r"(?:\s*(?:,|and|or|to|-|–)\s*\d+[A-Za-z]{0,2}(?:\([^()\s]{1,6}\))*)*)"
    r"\s+of\s+(?:the\s+)?",
    re.IGNORECASE,
)
_SECTION_NUMBER = re.compile(r"\d+")
# How far before a year to look for the name it dates.
_NAME_WINDOW = 200


@dataclass(frozen=True, slots=True)
class Statute:
    name: str
    year: int
    aliases: tuple[str, ...] = ()
    min_section: int | None = None
    max_section: int | None = None

    @property
    def title(self) -> str:
        return f"{self.name}, {self.year}"

    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


@dataclass(frozen=True, slots=True)
class StatuteProblem:
    """Why a draft's statute reference was rejected, naming the statute."""

    reason: Literal["unknown_statute", "year_mismatch", "section_out_of_range"]
    statute: str
    detail: str = ""
    # The list's own titles for the Act named ("Transfer of Property Act,
    # 1882"); empty when the Act isn't on the list.
    listed: tuple[str, ...] = ()


class StatuteRegistry:
    """The curated list, looked up by normalized name."""

    def __init__(self, statutes: Iterable[Statute]) -> None:
        self._statutes = tuple(statutes)
        self._by_name: dict[str, list[Statute]] = {}
        for statute in self._statutes:
            for name in statute.names():
                self._by_name.setdefault(_normalize(name), []).append(statute)

    @classmethod
    def from_file(cls, path: Path = DATA_FILE) -> StatuteRegistry:
        data = json.loads(path.read_text(encoding="utf-8"))
        statutes = []
        for entry in data["statutes"]:
            sections = entry.get("sections") or {}
            statutes.append(
                Statute(
                    name=entry["name"],
                    year=int(entry["year"]),
                    aliases=tuple(entry.get("aliases") or ()),
                    min_section=sections.get("min"),
                    max_section=sections.get("max"),
                )
            )
        return cls(statutes)

    @property
    def statutes(self) -> tuple[Statute, ...]:
        return self._statutes

    def named(self, name: str) -> list[Statute]:
        return list(self._by_name.get(_normalize(name), ()))

    def resolve_suffix(self, words: list[str]) -> tuple[list[Statute], list[str]] | None:
        """
        The statutes whose name ends ``words`` (a capitalized run read back
        from a year), with the words before that name; None when none does.
        The longest listed name wins.
        """

        for start in range(len(words)):
            found = self.named(" ".join(words[start:]))
            if found:
                return found, words[:start]
        return None

    def resolve_prefix(self, words: list[str]) -> list[Statute]:
        """The statutes whose name starts ``words``; the longest name wins."""

        for end in range(len(words), 0, -1):
            found = self.named(" ".join(words[:end]))
            if found:
                return found
        return []


@lru_cache(maxsize=1)
def default_registry() -> StatuteRegistry:
    return StatuteRegistry.from_file()


def check_statutes(text: str, registry: StatuteRegistry | None = None) -> StatuteProblem | None:
    """The first statute reference in ``text`` the list doesn't support."""

    registry = registry or default_registry()
    return _check_dated_names(text, registry) or _check_sections(text, registry)


def retry_reference(problem: StatuteProblem) -> str:
    """
    What a redraft is told about the statute the gate rejected: the name
    as the draft wrote it (model output, so the caller sends this as a
    reference block, never as an instruction) and, when the Act is on the
    list, its title and year as recorded.
    """

    named = f'The previous draft named "{problem.statute}".'
    if problem.reason == "year_mismatch":
        return f"{named} That Act is on record as: {'; '.join(problem.listed)}."
    if problem.reason == "section_out_of_range":
        return f"{named} {problem.listed[0]} has {problem.detail} only."
    return f"{named} No Act by that name and year could be confirmed."


def _check_dated_names(text: str, registry: StatuteRegistry) -> StatuteProblem | None:
    for match in _YEAR.finditer(text):
        before = text[max(0, match.start() - _NAME_WINDOW) : match.start()]
        if not re.search(r"[,\s]$", before) or re.search(r"\bof\s*$", before, re.IGNORECASE):
            # "1882" glued to a word, or "Act 4 of 1882" (an Act number).
            continue
        words = _name_before(before)
        if not words or not _reads_as_statute(words):
            continue
        year = int(match.group(1))
        resolved = registry.resolve_suffix(words)
        if resolved is None:
            return StatuteProblem(
                reason="unknown_statute",
                statute=f"{' '.join(_drop_leading(words))}, {year}",
            )
        statutes, extra = resolved
        if extra and not _only_leading(extra):
            # Listed name with unlisted words before it ("Gujarat Model
            # Tenancy Act"): another statute, not the listed one.
            return StatuteProblem(
                reason="unknown_statute",
                statute=f"{' '.join(_drop_leading(words))}, {year}",
            )
        if not any(statute.year == year for statute in statutes):
            return StatuteProblem(
                reason="year_mismatch",
                statute=f"{statutes[0].name}, {year}",
                detail=f"listed as {', '.join(s.title for s in statutes)}",
                listed=tuple(s.title for s in statutes),
            )
    return None


def _check_sections(text: str, registry: StatuteRegistry) -> StatuteProblem | None:
    for match in _SECTION.finditer(text):
        words = _name_after(text[match.end() : match.end() + _NAME_WINDOW])
        statutes = registry.resolve_prefix(words) if words else []
        ranged = [s for s in statutes if s.max_section is not None]
        if not ranged:
            continue
        statute = ranged[0]
        for number in _SECTION_NUMBER.findall(match.group("numbers")):
            section = int(number)
            low = statute.min_section or 1
            assert statute.max_section is not None
            if not low <= section <= statute.max_section:
                return StatuteProblem(
                    reason="section_out_of_range",
                    statute=f"Section {section} of the {statute.title}",
                    detail=f"sections {low}-{statute.max_section}",
                    listed=(statute.title,),
                )
    return None


def _tokens(text: str) -> list[str]:
    return [token.strip(",;:()[]*_\"'“”‘’") for token in text.split()]


def _is_name_word(word: str) -> bool:
    return bool(word) and (word[0].isupper() or word.lower() in _CONNECTORS)


def _name_before(text: str) -> list[str]:
    """The run of name words that ends ``text`` (read backwards)."""

    words: list[str] = []
    for raw in reversed(text.split()):
        word = _tokens(raw)[0] if raw else ""
        if not _is_name_word(word):
            break
        words.insert(0, word)
        if raw.rstrip().endswith((".", ":", ";")) and len(words) > 1:
            # A sentence or heading boundary inside the run.
            words.pop(0)
            break
    while words and words[0].lower() in _CONNECTORS:
        words.pop(0)
    return words


def _name_after(text: str) -> list[str]:
    """The run of name words that starts ``text``."""

    words: list[str] = []
    for raw in text.split():
        word = _tokens(raw)[0] if raw else ""
        if not _is_name_word(word):
            break
        words.append(word)
        if raw.endswith((",", ".", ";", ":", ")")):
            break
    while words and words[-1].lower() in _CONNECTORS:
        words.pop()
    return words


def _reads_as_statute(words: list[str]) -> bool:
    return any(word.lower() in _STATUTE_WORDS for word in words)


def _only_leading(words: list[str]) -> bool:
    """Words before a listed name that aren't part of it: articles and
    prepositions, or an all-capitals heading ("GOVERNING LAW")."""

    return all(word.lower() in _LEADING_WORDS or word.isupper() for word in words)


def _drop_leading(words: list[str]) -> list[str]:
    start = 0
    while start < len(words) - 1 and (
        words[start].lower() in _LEADING_WORDS or words[start].isupper()
    ):
        start += 1
    return words[start:]


def _normalize(name: str) -> str:
    name = name.lower().replace("&", "and")
    name = re.sub(r"[^\w\s]", " ", name)
    words = name.split()
    if words and words[0] == "the":
        words = words[1:]
    return " ".join(words)

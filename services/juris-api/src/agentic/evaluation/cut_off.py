"""
Whether an answer looks cut off: rules only, no model call.

Written after a provider ended every text field near 500 characters with
finish_reason "stop": 1 of section 43's 10 acts, scored as grounded, shown
as a whole answer. The finish reason alone doesn't tell, so the text's own
end is read too.

A rule that is wrong costs a second call and a warning on a good answer, so
each one looks only for what a finished text doesn't end with. Not signs of
a cut: a heading, a table, a citation, a blank to fill in ("Date:"), a list
item with no full stop. The word rules are English; a text in another script
gets the finish reason, quotes, brackets and code blocks.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from enum import StrEnum

from adapters.clients.llm.base import OUTPUT_CAP_FINISH_REASONS


class CutOffSignal(StrEnum):
    """What gave it away. Logged and stored; never the text."""

    OUTPUT_CAP = "output_cap"
    OPEN_CODE_BLOCK = "open_code_block"
    OPEN_QUOTE = "open_quote"
    OPEN_BRACKET = "open_bracket"
    TRAILING_PUNCTUATION = "trailing_punctuation"
    CONNECTING_WORD = "connecting_word"
    NOTHING_AFTER_COLON = "nothing_after_colon"
    # The answer lists fewer items than its source. Can be wrong (the user
    # may have asked for some of them), so it never makes an answer incomplete.
    SHORT_LIST = "short_list"


_PAIRS = {"(": ")", "[": "]", "{": "}", "“": "”", "«": "»", "【": "】"}
_QUOTES_END = "”»"
_SENTENCE_END = tuple(".!?…")
_LIST_MARK = re.compile(r"^\s*(?:[-*•+]|\(?[0-9]{1,3}[.)]|\(?[a-zA-Z][.)]|\(?[ivxlc]+[.)])\s+")
# "[source / chunk 8]" or "【source】" after the last sentence.
_CITATIONS = re.compile(r"(?:\s*(?:\[[^\[\]\n]{1,80}\]|【[^【】\n]{1,80}】))+\s*\.?$")
# Never the last word of anything.
_NEVER_LAST = frozenset("a an the and or nor if than whose into upon between".split())
# Can end a heading or a list item ("what it consists of"), not a long sentence.
_SELDOM_LAST = frozenset(
    "of to in on by for with from at as is are was were be that which who whom any such "
    "this these those when where under but shall may must".split()
)
_PROSE_WORDS = 8
_PROMISES_MORE = re.compile(
    r"\b(following|follows|below|includes?|including|namely|are|is|that|means)\W*$", re.I
)


def find_cut_off(text: str, *, finish_reason: str | None = None) -> CutOffSignal | None:
    """The first sign that ``text`` stopped before it was finished, or None."""

    if finish_reason in OUTPUT_CAP_FINISH_REASONS:
        return CutOffSignal.OUTPUT_CAP
    text = text.rstrip()
    if not text:
        return None
    if len(re.findall(r"^\s*```", text, re.M)) % 2:
        return CutOffSignal.OPEN_CODE_BLOCK
    line = text.splitlines()[-1].strip()
    if line.startswith("|") or line.endswith("|") or re.match(r"#{1,6}\s", line):
        return None

    unclosed: list[str] = []
    for char in line:
        if char in _PAIRS:
            unclosed.append(_PAIRS[char])
        elif unclosed and char == unclosed[-1]:
            unclosed.pop()  # a closer with nothing open ("a) ...") is ignored
    if unclosed:
        quote = unclosed[-1] in _QUOTES_END
        return CutOffSignal.OPEN_QUOTE if quote else CutOffSignal.OPEN_BRACKET
    # In the whole text too: a quotation can start on an earlier line.
    if line.count('"') % 2 and text.count('"') % 2:
        return CutOffSignal.OPEN_QUOTE

    return _unfinished_wording(line) if _is_latin(line) else None


def _unfinished_wording(line: str) -> CutOffSignal | None:
    end = _CITATIONS.sub("", line).rstrip("*_ ")
    if not any(char.isalnum() for char in end) or end.endswith(_SENTENCE_END):
        return None  # a rule ("---"), or a finished sentence
    if end.endswith(":"):
        return CutOffSignal.NOTHING_AFTER_COLON if _PROMISES_MORE.search(end) else None
    if end.endswith((",", "-", "–", "—")):
        return CutOffSignal.TRAILING_PUNCTUATION
    words = re.split(r"[\s(\[\"“]+", end)
    last = words[-1]
    if len(last) == 1 and last.isupper():
        return None  # "Schedule A"
    prose = len(words) >= _PROSE_WORDS and not _LIST_MARK.match(line)
    if last.lower() in _NEVER_LAST or (prose and last.lower() in _SELDOM_LAST):
        return CutOffSignal.CONNECTING_WORD
    return None


def _is_latin(text: str) -> bool:
    letters = [char for char in text if char.isalpha()]
    latin = sum("LATIN" in unicodedata.name(char, "") for char in letters)
    return latin >= 0.8 * len(letters)


# -- lists -----------------------------------------------------------------------------

_MIN_SOURCE_ITEMS = 3
_CLAUSE = re.compile(r"(?:^|\s|\[)\(([a-z])\)\s")
# The answer says it isn't the whole list, or the user didn't ask for it.
_A_SELECTION = re.compile(
    r"\b(such as|for example|for instance|some of|among others?|including|e\.g\.|examples?|"
    r"main|key|most (?:relevant|important)|first|any (?:one|two|three)|few|briefly|summary|summaries|summari[sz]\w+)\b",
    re.I,
)
_ONE_CLAUSE = re.compile(r"\([a-z]\)|\b(?:sub-?)?clause\s+[a-z]\b", re.I)


def find_short_list(*, answer: str, question: str, evidence: Sequence[str]) -> CutOffSignal | None:
    """
    SHORT_LIST when the answer ends inside a list that follows a source's
    (a), (b), (c) ... in order and stops before the source does.
    """

    lines = answer.rstrip().splitlines()
    items = [_LIST_MARK.sub("", line) for line in lines if _LIST_MARK.match(line)]
    around = "\n".join(line for line in lines if not _LIST_MARK.match(line))
    if (
        not items
        or not _LIST_MARK.match(lines[-1])
        or _A_SELECTION.search(around)
        or _A_SELECTION.search(question)
        or _ONE_CLAUSE.search(question)
    ):
        return None
    source = _longest_clause_run("\n".join(evidence))
    if len(source) < _MIN_SOURCE_ITEMS or len(items) >= len(source):
        return None
    follows = all(_same_item(item, clause) for item, clause in zip(items, source, strict=False))
    return CutOffSignal.SHORT_LIST if follows else None


def _longest_clause_run(text: str) -> list[set[str]]:
    """The words of each clause in the longest (a), (b), (c) ... in ``text``."""

    marks = list(_CLAUSE.finditer(text))
    best: list[set[str]] = []
    for start, mark in enumerate(marks):
        if mark[1] != "a":
            continue
        run: list[set[str]] = []
        for index in range(start, len(marks)):
            if marks[index][1] == chr(ord("a") + len(run)):
                end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
                run.append(_words(text[marks[index].end() : end][:400]))
            elif marks[index][1] == "a":
                break  # the next list
        best = max(best, run, key=len)
    return best


def _same_item(item: str, clause: set[str]) -> bool:
    words = _words(item)
    return bool(words) and len(words & clause) >= max(1, 0.5 * len(words))


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{4,}", text.lower()))

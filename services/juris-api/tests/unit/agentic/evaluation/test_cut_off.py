"""
Which answers look cut off. section_43_replies.json holds real model replies
to one question about a public Act: five a provider ended near 500
characters with finish_reason "stop", three whole ones, and two drafts cut
the same way.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentic.evaluation.cut_off import CutOffSignal, find_cut_off, find_short_list

REAL = json.loads(Path(__file__).with_name("section_43_replies.json").read_text(encoding="utf-8"))
QUESTION, EVIDENCE = REAL["question"], [REAL["evidence"]]
CLAUSES = "".join(
    f"\n({letter}) does the {word} thing"
    for letter, word in zip(
        "abcdefghij",
        "first second third fourth fifth sixth seventh eighth ninth tenth".split(),
        strict=True,
    )
)


def _signal(answer: str, question: str = QUESTION) -> CutOffSignal | None:
    return find_cut_off(answer, finish_reason="stop") or find_short_list(
        answer=answer, question=question, evidence=EVIDENCE
    )


@pytest.mark.parametrize("name", REAL["cut"])
def test_a_real_reply_that_was_cut_off_is_flagged(name: str) -> None:
    assert _signal(REAL["cut"][name]) is not None


@pytest.mark.parametrize("name", REAL["cut_drafts"])
def test_a_real_draft_that_was_cut_off_is_flagged(name: str) -> None:
    assert find_cut_off(REAL["cut_drafts"][name], finish_reason="stop") is not None


@pytest.mark.parametrize("name", REAL["whole"])
def test_a_real_whole_reply_is_not_flagged(name: str) -> None:
    assert _signal(REAL["whole"][name]) is None


@pytest.mark.parametrize(
    ("ending", "signal"),
    [
        ('He must pay "the full', CutOffSignal.OPEN_QUOTE),
        ("He must pay “the full", CutOffSignal.OPEN_QUOTE),
        ("any person (including a", CutOffSignal.OPEN_BRACKET),
        ("as shown [it_act_2000 / chu", CutOffSignal.OPEN_BRACKET),
        ("```python\nprint(1)", CutOffSignal.OPEN_CODE_BLOCK),
        ("damages the computer,", CutOffSignal.TRAILING_PUNCTUATION),
        ("The penalty is as follows –", CutOffSignal.TRAILING_PUNCTUATION),
        ("- access to the", CutOffSignal.CONNECTING_WORD),
        ("The Controller may, on an application made to it, act by", CutOffSignal.CONNECTING_WORD),
        ("The section covers the following:", CutOffSignal.NOTHING_AFTER_COLON),
        ("**The acts are:**", CutOffSignal.NOTHING_AFTER_COLON),
        ("यह धारा (कंप्यूटर", CutOffSignal.OPEN_BRACKET),
    ],
)
def test_an_ending_no_finished_answer_has(ending: str, signal: CutOffSignal) -> None:
    assert find_cut_off(f"Section 43 applies.\n\n{ending}", finish_reason="stop") is signal


@pytest.mark.parametrize("reason", ["length", "max_tokens"])
def test_an_answer_that_used_all_its_tokens_is_always_cut_off(reason: str) -> None:
    assert find_cut_off("A finished sentence.", finish_reason=reason) is CutOffSignal.OUTPUT_CAP


@pytest.mark.parametrize(
    "ending",
    [
        "## Penalties",
        "| Act | Penalty |\n|---|---|\n| (a) access | up to one crore |",
        "- unauthorised access\n- damage to data",
        "- what the offence consists of\n- the person it applies to",
        "the owner's permission is needed (see chunk 8)",
        "the owner's permission is needed [it_act_2000 / chunk 65]",
        "the owner's permission is needed 【it_act_2000】",
        'He must pay "damages by way of compensation"',
        'It is called "the"',
        'The section says "If any person:\n(a) accesses it; or\n(b) copies it."',
        "Date:",
        "Signature of the Lessor: ____________",
        "Witness 1:\nName:\nAddress:",
        "The premises are described in Schedule A",
        "---",
        "a) access b) copying c) a virus",
        "यह धारा कंप्यूटर को नुकसान के बारे में है",
        "यह धारा कंप्यूटर को नुकसान के बारे में है,",
        "இந்தப் பிரிவு கணினிக்கு ஏற்படும் சேதம் பற்றியது",
        "",
    ],
)
def test_an_ending_a_finished_answer_can_have(ending: str) -> None:
    assert find_cut_off(f"Section 43 applies.\n\n{ending}", finish_reason="stop") is None


def _listed(count: int) -> str:
    return "The acts are:" + "".join(
        f"\n- {line[4:]}" for line in CLAUSES.strip().splitlines()[:count]
    )


@pytest.mark.parametrize(
    ("count", "expected"), [(1, CutOffSignal.SHORT_LIST), (9, CutOffSignal.SHORT_LIST), (10, None)]
)
def test_a_list_that_stops_before_its_source(count: int, expected: CutOffSignal | None) -> None:
    found = find_short_list(
        answer=_listed(count), question="What is an offence?", evidence=[CLAUSES]
    )
    assert found is expected


@pytest.mark.parametrize(
    ("answer", "question", "evidence"),
    [
        (_listed(3).replace("are:", "include, for example:"), "What is an offence?", CLAUSES),
        (_listed(1), "What does clause (a) say?", CLAUSES),
        (_listed(2), "Give me two examples of an offence.", CLAUSES),
        (_listed(3) + "\n\nEach is an offence.", "What is an offence?", CLAUSES),
        (_listed(3), "What is an offence?", "Whoever does the first thing is liable."),
        ("- unrelated words entirely\n- nothing shared here", "What is an offence?", CLAUSES),
        ("It is any of ten acts.", "What is an offence?", CLAUSES),
    ],
    ids=[
        "says it is a selection",
        "one clause asked for",
        "a few asked for",
        "text after the list",
        "source has no list",
        "another list",
        "no list",
    ],
)
def test_a_list_that_need_not_be_whole(answer: str, question: str, evidence: str) -> None:
    assert find_short_list(answer=answer, question=question, evidence=[evidence]) is None

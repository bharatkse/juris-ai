"""
The answer's PII review keeps public legal and institutional names and
still redacts personal data (config/guardrails.py DEFAULT_PII_ALLOWLIST).

Before the allowlist, a general-knowledge answer about Article 21 read
"interpreted by [REDACTED:ORGANIZATION]" (the Supreme Court); on the
labeled set below: 33 false redactions in 20 legal sentences, precision
0.302, recall 1.000. With it: 0 false redactions, precision 0.941, recall
1.000 (2026-12-07).
"""

from __future__ import annotations

import pytest

from agentic.guardrails.pii import PERSONAL_DATA_ENTITIES, PresidioPIIDetector
from config.guardrails import DEFAULT_PII_ALLOWLIST, GuardrailSettings
from tests.unit.agentic.guardrails.pii_legal_cases import (
    FALSE_POSITIVE_CASES,
    TRUE_POSITIVE_CASES,
)


@pytest.fixture(scope="module")
def answer_detector() -> PresidioPIIDetector:
    return PresidioPIIDetector(allowlist=DEFAULT_PII_ALLOWLIST)


@pytest.fixture(scope="module")
def plain_detector() -> PresidioPIIDetector:
    return PresidioPIIDetector()


@pytest.mark.parametrize("text", FALSE_POSITIVE_CASES)
def test_legal_and_institutional_names_are_not_redacted(
    answer_detector: PresidioPIIDetector, text: str
) -> None:
    redacted, _ = answer_detector.review(text=text, evidence_text="")

    assert redacted == text


@pytest.mark.parametrize(("text", "spans"), TRUE_POSITIVE_CASES)
def test_personal_data_is_still_redacted(
    answer_detector: PresidioPIIDetector, text: str, spans: tuple[str, ...]
) -> None:
    redacted, _ = answer_detector.review(text=text, evidence_text="")

    for span in spans:
        assert span not in redacted, redacted


def test_precision_and_recall_on_the_labeled_sets(answer_detector: PresidioPIIDetector) -> None:
    redactions = sum(
        answer_detector.review(text=text, evidence_text="")[0].count("[REDACTED:")
        for text in (*FALSE_POSITIVE_CASES, *(t for t, _ in TRUE_POSITIVE_CASES))
    )
    expected = [(t, s) for t, spans in TRUE_POSITIVE_CASES for s in spans]
    found = sum(
        1
        for text, span in expected
        if span not in answer_detector.review(text=text, evidence_text="")[0]
    )

    assert found / len(expected) == 1.0  # recall
    assert found / redactions >= 0.9  # precision


def test_the_reported_answer_keeps_the_supreme_court(answer_detector: PresidioPIIDetector) -> None:
    text = (
        "Article 21 of the Constitution of India guarantees life and personal liberty. It has "
        "been interpreted by the Supreme Court to protect privacy, health and livelihood."
    )

    assert answer_detector.review(text=text, evidence_text="")[0] == text


def test_without_the_allowlist_the_old_behaviour_is_unchanged(
    plain_detector: PresidioPIIDetector,
) -> None:
    # The user-memory guard builds its detector without an allowlist.
    redacted, _ = plain_detector.review(
        text="It was interpreted by the Supreme Court.", evidence_text=""
    )

    assert "[REDACTED:ORGANIZATION]" in redacted


def test_the_allowlist_never_covers_ids_or_contact_details() -> None:
    detector = PresidioPIIDetector(allowlist=(r".+",))  # everything "allowed"

    redacted, _ = detector.review(
        text="Email priya@example.com, PAN ABCDE1234F, phone 9876543210.", evidence_text=""
    )

    assert "priya@example.com" not in redacted
    assert "ABCDE1234F" not in redacted
    assert "9876543210" not in redacted


@pytest.mark.parametrize("entity", sorted(PERSONAL_DATA_ENTITIES))
def test_personal_data_types_cant_be_disabled(entity: str) -> None:
    entities = [e for e in (*PERSONAL_DATA_ENTITIES, "ORGANIZATION", "LOCATION") if e != entity]

    with pytest.raises(ValueError, match=entity):
        PresidioPIIDetector(entities=entities)


def test_organization_and_location_can_be_disabled() -> None:
    detector = PresidioPIIDetector(entities=sorted(PERSONAL_DATA_ENTITIES))

    redacted, _ = detector.review(text="It was heard by the Supreme Court.", evidence_text="")

    assert "ORGANIZATION" not in redacted


def test_unknown_entity_types_are_rejected() -> None:
    with pytest.raises(ValueError, match="NOT_AN_ENTITY"):
        PresidioPIIDetector(entities=[*PERSONAL_DATA_ENTITIES, "NOT_AN_ENTITY"])


def test_the_settings_default_to_the_legal_allowlist_and_every_entity() -> None:
    settings = GuardrailSettings()

    assert settings.GUARDRAIL_PII_ALLOWLIST == list(DEFAULT_PII_ALLOWLIST)
    assert settings.GUARDRAIL_PII_ENTITIES is None

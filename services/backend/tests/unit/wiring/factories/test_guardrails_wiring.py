"""
The answer's PII detector gets the configured entity types and the legal
allowlist (config/guardrails.py); the user-memory guard keeps its own.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from wiring.factories import guardrails as guardrails_factory


def test_the_answer_pii_detector_gets_the_entities_and_allowlist() -> None:
    settings = MagicMock()
    settings.guardrails.GUARDRAIL_SPACY_MODEL = "en_core_web_sm"
    settings.guardrails.GUARDRAIL_PII_ENTITIES = ["PERSON"]
    settings.guardrails.GUARDRAIL_PII_ALLOWLIST = [r"Supreme\s+Court"]

    with (
        patch.object(guardrails_factory, "PresidioPIIDetector") as detector,
        patch.object(guardrails_factory, "build_llm_judge"),
        patch.object(guardrails_factory, "HarmfulContentJudge"),
        patch.object(guardrails_factory, "OutputGuardrailService"),
    ):
        guardrails_factory.create_output_guardrail_service(settings=settings, cache=MagicMock())

    detector.assert_called_once_with(
        spacy_model="en_core_web_sm",
        entities=["PERSON"],
        allowlist=[r"Supreme\s+Court"],
    )

from __future__ import annotations

from typing import Literal

from pydantic import Field

from config.base import BaseAppSettings
from config.llm_providers import llm_spec

# Indian states and union territories (public geography, not personal data).
_STATES = (
    "Andhra Pradesh|Arunachal Pradesh|Assam|Bihar|Chhattisgarh|Goa|Gujarat|Haryana|"
    "Himachal Pradesh|Jharkhand|Karnataka|Kerala|Madhya Pradesh|Maharashtra|Manipur|"
    "Meghalaya|Mizoram|Nagaland|Odisha|Punjab|Rajasthan|Sikkim|Tamil Nadu|Telangana|"
    "Tripura|Uttar Pradesh|Uttarakhand|West Bengal|Delhi|Jammu and Kashmir|Ladakh|"
    "Puducherry|Chandigarh|Lakshadweep|Andaman and Nicobar Islands|"
    "Dadra and Nagar Haveli and Daman and Diu"
)
_NAME = r"[A-Z][A-Za-z.'&-]*"

# Public legal and institutional names a legal answer legitimately names:
# the PII guardrail doesn't redact a person/organization/location
# detection lying entirely inside one of these (agentic/guardrails/pii.py).
# Regular expressions, matched case-insensitively. Private individuals'
# names, contact details and ID numbers are never covered.
DEFAULT_PII_ALLOWLIST: tuple[str, ...] = (
    # Courts and tribunals.
    r"(?:Hon'?ble\s+)?Supreme\s+Court(?:\s+of\s+India)?",
    rf"(?:{_NAME}\s+){{0,3}}High\s+Court(?:\s+of\s+(?:Judicature\s+(?:at|for)\s+)?{_NAME}(?:\s+(?:and|&)\s+{_NAME})*)?",
    rf"(?:{_NAME}\s+){{0,5}}(?:Tribunal|Commission|Authority|Board)(?:\s+of\s+India)?",
    r"(?:District|Sessions|Family|Consumer)\s+(?:Court|Forum|Commission)",
    # Legislatures.
    r"Parliament(?:\s+of\s+India)?|Lok\s+Sabha|Rajya\s+Sabha|"
    r"(?:State\s+)?Legislative\s+(?:Assembly|Council)|state\s+legislatures?",
    # The Union, the States, ministries and constitutional offices.
    r"Union\s+of\s+India|Government\s+of\s+India|Central\s+Government|State\s+Government",
    rf"(?:State|Government)\s+of\s+(?:{_STATES})",
    rf"(?:Ministry|Department)\s+of\s+{_NAME}(?:\s+(?:and|of|for|&|{_NAME}))*",
    r"(?:President|Vice[- ]President|Prime\s+Minister|Chief\s+Justice|Attorney[- ]General|"
    r"Solicitor[- ]General|Comptroller\s+and\s+Auditor[- ]General|Governor)(?:\s+of\s+India)?",
    # Regulators and public bodies.
    r"Reserve\s+Bank\s+of\s+India|RBI|SEBI|Securities\s+and\s+Exchange\s+Board\s+of\s+India|"
    r"TRAI|NITI\s+Aayog|Election\s+Commission(?:\s+of\s+India)?",
    # The Constitution, statutes and their provisions.
    r"Constitution(?:\s+of\s+India)?|Article\s+\d+[A-Z]?",
    rf"(?:{_NAME}\s+){{1,8}}(?:Act|Code|Sanhita|Adhiniyam|Rules|Regulations|Ordinance)(?:,?\s+\d{{4}})?",
    # Names of identifier types (the numbers themselves stay redacted:
    # IN_PAN/IN_AADHAAR are structured IDs, never allowlisted).
    r"PAN|Aadhaar|GSTIN|UPI|Permanent\s+Account\s+Number|Voter\s+ID",
    # Public geography.
    rf"India|{_STATES}",
    # Reported public-law cases: a party against the Union or a State.
    # Private-v-private case names are not covered.
    rf"{_NAME}(?:\s+{_NAME}){{0,4}}\s+vs?\.?\s+(?:Union\s+of\s+India|State\s+of\s+(?:{_STATES}))",
)


class GuardrailSettings(BaseAppSettings):
    """
    Output guardrail (PII redaction / harmful-content) configuration.
    """

    # Small spaCy model, not the default en_core_web_lg -- see
    # agentic/guardrails/pii.py's module docstring for why. Overridable
    # per-deployment (e.g. a larger model) without a code change.
    GUARDRAIL_SPACY_MODEL: str = "en_core_web_sm"

    # Bounded regenerate-on-block loop for harmful content (see
    # AIOrchestrator.handle()): the first attempt plus this many
    # regenerate attempts before falling back to a fixed refusal.
    # Mirrors the existing bounded-retry pattern in
    # AgentContinuationService._gate_final -- never unbounded.
    GUARDRAIL_MAX_REGENERATE_ATTEMPTS: int = 1

    # Entity types the answer's PII review acts on. Personal-data types
    # (person, phone, email, PAN, Aadhaar, card/bank/SSN, IP, crypto) can't
    # be removed (agentic/guardrails/pii.py PERSONAL_DATA_ENTITIES; startup
    # fails); ORGANIZATION and LOCATION can. None: every type.
    GUARDRAIL_PII_ENTITIES: list[str] | None = None

    # Public legal/institutional names never redacted from an answer
    # (regular expressions; replaces the default list when set). Applies
    # to person/organization/location detections only, never to IDs or
    # contact details. Not used by the user-memory guard.
    GUARDRAIL_PII_ALLOWLIST: list[str] = Field(default_factory=lambda: list(DEFAULT_PII_ALLOWLIST))

    # ------------------------------------------------------------------
    # Input screening (review S6): each chat message is checked for
    # prompt attacks before any model acts on it.
    # ------------------------------------------------------------------

    # Off: messages go straight on, as before S6.
    INPUT_GUARD_ENABLED: bool = True

    # Prompt-attack classifier on the internal provider: Meta Prompt Guard 2
    # 86M (default: llm_providers.yaml defaults.internal). A *preview* model
    # there: it may be withdrawn at short notice (the local classifier covers
    # that). It
    # targets instruction overrides, not harmful requests; the output
    # guardrail's harmful-content judge covers those. Empty: the local
    # model's classifier only (no hosted call).
    INPUT_GUARD_MODEL: str = Field(
        default_factory=lambda: llm_spec().defaults.internal.prompt_guard_model
    )

    # A message is flagged when any window's classifier score is at least
    # this. From the false-positive check (scripts/python/
    # evaluate_input_guard.py, docs/configuration.md): benign questions
    # score <= 0.1, attacks >= 0.998.
    INPUT_GUARD_THRESHOLD: float = Field(default=0.5, gt=0.0, le=1.0)

    # What a flagged message does. "monitor": allowed, counted and logged
    # (score, length, request id) -- the default, because the classifier
    # flags some pasted contract clauses ("new instructions ... shall
    # supersede ... disregard the superseded instructions"). "reject": 422
    # INPUT_REJECTED. The heuristic layer rejects either way.
    INPUT_GUARD_CLASSIFIER_ACTION: Literal["monitor", "reject"] = "monitor"

    # Wall-clock budget for the hosted classifier on one window.
    INPUT_GUARD_TIMEOUT_S: float = Field(default=1.5, gt=0.0)

    # With no usable key, or when the provider can't answer, the local model
    # classifies instead (agentic/guardrails/prompt_attack.py), within this
    # many seconds per window (CPU timings: see docs/configuration.md).
    INPUT_GUARD_LOCAL_TIMEOUT_S: float = Field(default=60.0, gt=0.0)

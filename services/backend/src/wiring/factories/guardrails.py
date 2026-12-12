"""
Output and input guardrail composition.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentic.guardrails.harmful_content import HarmfulContentJudge
from agentic.guardrails.input import InputGuardrailService, PromptAttackScorer
from agentic.guardrails.pii import PresidioPIIDetector
from agentic.guardrails.service import OutputGuardrailService
from core.dto.clients.llm import LLMMessageDTO, LLMRequestDTO
from core.dto.inference import LLMInferenceConfig
from core.enums import LLMProviderEnum, MessageRoleEnum
from wiring.factories.evaluation import build_llm_judge

if TYPE_CHECKING:
    from adapters.cache.base import AbstractCache
    from adapters.clients.resolver import LLMResolver
    from config.settings import Settings


def create_output_guardrail_service(
    *,
    settings: Settings,
    cache: AbstractCache,
    llm_resolver: LLMResolver | None = None,
) -> OutputGuardrailService:
    """
    Build the OutputGuardrailService.

    PresidioPIIDetector loads a spaCy model at construction time --
    like clients.embedding_provider/hybrid_retriever, this must happen
    exactly once at process startup (composition.py), never per
    request. The harmful-content judge reuses the same cached,
    temperature=0.0 Judge groundedness/relevance already use (see
    agentic/guardrails/harmful_content.py's docstring).
    """

    return OutputGuardrailService(
        pii_detector=PresidioPIIDetector(
            spacy_model=settings.guardrails.GUARDRAIL_SPACY_MODEL,
            # Answers only: public legal and institutional names stay in
            # the text; personal data is still redacted (config/guardrails.py).
            entities=settings.guardrails.GUARDRAIL_PII_ENTITIES,
            allowlist=settings.guardrails.GUARDRAIL_PII_ALLOWLIST,
        ),
        harmful_content_judge=HarmfulContentJudge(
            # The application's shared resolver: no clients of its own.
            judge=build_llm_judge(settings=settings, cache=cache, llm_resolver=llm_resolver),
        ),
    )


def build_prompt_attack_scorer(
    *,
    model: str,
    llm_resolver: LLMResolver,
) -> PromptAttackScorer:
    """
    Score one text window with the prompt-attack classifier on Groq.

    Prompt Guard 2 answers with the probability that the text is a prompt
    attack as the message text (e.g. "0.9995"), and no completion tokens.
    Anything that doesn't parse as a number in [0, 1] is an error, which
    INPUT_GUARD_FAIL_MODE then decides.
    """

    async def score(text: str) -> float:
        client = llm_resolver.get(LLMProviderEnum.GROQ)
        response = await client.generate(
            request=LLMRequestDTO(
                messages=(LLMMessageDTO(role=MessageRoleEnum.USER, content=text),),
                inference=LLMInferenceConfig(temperature=0.0, model=model),
            ),
        )

        value = float(response.content.strip())
        if not 0.0 <= value <= 1.0:
            raise ValueError("Prompt-attack score out of range.")

        return value

    return score


def create_input_guardrail_service(
    *,
    settings: Settings,
    llm_resolver: LLMResolver,
) -> InputGuardrailService | None:
    """
    Build the input guardrail (review S6), or None when
    INPUT_GUARD_ENABLED is off. Built once at startup (main.py's lifespan)
    and read from app.state by the chat dependency. With INPUT_GUARD_MODEL
    empty only the heuristic layer runs.
    """

    guardrails = settings.guardrails

    if not guardrails.INPUT_GUARD_ENABLED:
        return None

    model = guardrails.INPUT_GUARD_MODEL.strip()

    return InputGuardrailService(
        scorer=(
            build_prompt_attack_scorer(model=model, llm_resolver=llm_resolver) if model else None
        ),
        threshold=guardrails.INPUT_GUARD_THRESHOLD,
        timeout_seconds=guardrails.INPUT_GUARD_TIMEOUT_S,
        fail_mode=guardrails.INPUT_GUARD_FAIL_MODE,
        classifier_action=guardrails.INPUT_GUARD_CLASSIFIER_ACTION,
    )

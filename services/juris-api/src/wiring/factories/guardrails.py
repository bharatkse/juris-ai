"""
Output and input guardrail composition.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from adapters.clients.llm.internal import LOCAL_FALLBACK_ERRORS
from adapters.observability.logger import get_logger
from agentic.guardrails.harmful_content import HarmfulContentJudge
from agentic.guardrails.input import InputGuardrailService, PromptAttackScorer
from agentic.guardrails.pii import PresidioPIIDetector
from agentic.guardrails.prompt_attack import LocalPromptAttackClassifier
from agentic.guardrails.service import OutputGuardrailService
from core.dto.clients.llm import LLMMessageDTO, LLMRequestDTO
from core.dto.inference import LLMInferenceConfig
from core.enums import MessageRoleEnum
from core.llm_models import LOCAL_PROVIDER
from wiring.factories.evaluation import build_llm_judge

if TYPE_CHECKING:
    from adapters.cache.base import AbstractCache
    from adapters.clients.resolver import LLMResolver
    from config.settings import Settings

logger = get_logger(__name__)

# The hosted classifier couldn't score the window: ask the local model instead.
_HOSTED_GAVE_UP: tuple[type[Exception], ...] = (*LOCAL_FALLBACK_ERRORS, TimeoutError, ValueError)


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
    hosted_timeout_s: float,
    local_timeout_s: float,
) -> PromptAttackScorer:
    """
    Score one text window for prompt attacks.

    The internal provider has a usable key: its classifier (``model``), which answers with the
    probability that the text is a prompt attack as the message text (e.g.
    "0.9995"), within ``hosted_timeout_s``. Anything that doesn't parse as a
    number in [0, 1] is an error. No usable key there, or can't answer
    (LOCAL_FALLBACK_ERRORS, or its time is up): the local model's
    classifier (agentic/guardrails/prompt_attack.py), within
    ``local_timeout_s``. When that fails too, the error reaches the guard,
    which refuses the message (it never fails open).
    """

    internal = llm_resolver.internal()
    local = LocalPromptAttackClassifier(llm_client=llm_resolver.get(LOCAL_PROVIDER))

    async def on_hosted(text: str) -> float:
        response = await llm_resolver.get().generate(
            request=LLMRequestDTO(
                messages=(LLMMessageDTO(role=MessageRoleEnum.USER, content=text),),
                inference=LLMInferenceConfig(temperature=0.0, model=model),
            ),
        )
        value = float(response.content.strip())
        if not 0.0 <= value <= 1.0:
            raise ValueError("Prompt-attack score out of range.")
        return value

    async def on_local(text: str) -> float:
        async with asyncio.timeout(local_timeout_s):
            return await local.score(text)

    async def score(text: str) -> float:
        if model and (await internal.route()).provider != LOCAL_PROVIDER:
            try:
                async with asyncio.timeout(hosted_timeout_s):
                    return await on_hosted(text)
            except _HOSTED_GAVE_UP as exc:
                logger.warning(
                    "Prompt-attack classifier failed on the hosted provider; asking the local model.",
                    extra={"operation": "input_guard", "error_type": type(exc).__name__},
                )
        return await on_local(text)

    return score


def create_input_guardrail_service(
    *,
    settings: Settings,
    llm_resolver: LLMResolver,
) -> InputGuardrailService | None:
    """
    Build the input guardrail (review S6), or None when
    INPUT_GUARD_ENABLED is off. Built once at startup (main.py's lifespan)
    and read from app.state by the chat dependency. The classifier layer is
    always there: the hosted classifier (INPUT_GUARD_MODEL; empty skips it),
    else the local model.
    """

    guardrails = settings.guardrails

    if not guardrails.INPUT_GUARD_ENABLED:
        return None

    return InputGuardrailService(
        scorer=build_prompt_attack_scorer(
            model=guardrails.INPUT_GUARD_MODEL.strip(),
            llm_resolver=llm_resolver,
            hosted_timeout_s=guardrails.INPUT_GUARD_TIMEOUT_S,
            local_timeout_s=guardrails.INPUT_GUARD_LOCAL_TIMEOUT_S,
        ),
        threshold=guardrails.INPUT_GUARD_THRESHOLD,
        # The hosted attempt, then the local model's.
        timeout_seconds=guardrails.INPUT_GUARD_TIMEOUT_S + guardrails.INPUT_GUARD_LOCAL_TIMEOUT_S,
        classifier_action=guardrails.INPUT_GUARD_CLASSIFIER_ACTION,
    )

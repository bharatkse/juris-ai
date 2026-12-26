"""
The provider spec (config/llm_providers.py): the per-provider timeouts and
the rules that keep them consistent, and what a bad spec file says.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from config.llm_providers import (
    HOSTED_TURN_DEADLINE_CAP_S,
    SPEC_FILE,
    SPEC_FILE_ENV,
    LLMSpecError,
    ProviderSpec,
    default_llm_providers,
    load_llm_spec,
)
from config.model_catalog import ModelCapabilities, default_model_catalog
from config.settings import Settings
from core.exceptions.client import ClientConfigurationError
from core.llm_roles import LLMRoleEnum
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.factories.llm_resolver import build_llm_resolver


def _hosted(**fields: Any) -> ProviderSpec:
    return ProviderSpec(
        label="Hosted", base_url="https://h", needs_key=True, models_url="https://h", **fields
    )


@pytest.mark.parametrize(
    "name",
    ["Authorization", "authorization", "Proxy-Authorization", "x-api-key", "X-API-Key", "api-key",
     "X-Auth-Token", "Cookie", "Content-Type", "content-type", "Host", "Content-Length"],
)  # fmt: skip
def test_extra_headers_never_set_a_key_or_what_the_client_sets(name: str) -> None:
    with pytest.raises(ValidationError, match="can't be set here"):
        _hosted(extra_headers={name: "hidden-value"})


@pytest.mark.parametrize(
    ("headers", "problem"),
    [
        ({"X-Retries": 3}, "valid string"),
        ({"X-On": True}, "valid string"),
        ({"X-None": None}, "valid string"),
        ({"X Team": "a"}, "not a header name"),
        ({"": "a"}, "not a header name"),
        ({"X-Team": "a\r\nHost: b"}, "one line"),
        ({"X-Team": "a", "x-team": "b"}, "set twice"),
    ],
)
def test_an_extra_header_that_cannot_be_sent_is_refused(
    headers: dict[str, Any], problem: str
) -> None:
    with pytest.raises(ValidationError, match=problem):
        _hosted(extra_headers=headers)


@pytest.mark.parametrize(
    ("url", "problem"),
    [
        ("http://h/me", "must be an https URL"),
        ("/me", "must be an https URL"),
        ("https://other/me", "must be on base_url's host"),
        ("https://sub.h/me", "must be on base_url's host"),
        ("https://user:pass@h/me", "must not hold a user name"),
        ("https://h:port/me", "not a URL"),
    ],
)
def test_a_validate_url_off_the_provider_s_host_is_refused(url: str, problem: str) -> None:
    with pytest.raises(ValidationError, match=problem):
        _hosted(validate_url=url)
    assert _hosted(validate_url="https://H/me").validate_url == "https://H/me"


def test_a_validate_url_needs_a_key_to_check() -> None:
    with pytest.raises(ValidationError, match="needs a provider with a key"):
        ProviderSpec(
            label="Ours",
            base_url="https://h",
            needs_key=False,
            models_url="https://h",
            validate_url="https://h/me",
        )


def test_no_provider_sets_extra_headers_or_a_validate_url() -> None:
    for spec in default_llm_providers().values():
        assert (spec.extra_headers, spec.validate_url) == ({}, None)


def test_an_agent_budget_longer_than_the_turn_is_refused() -> None:
    with pytest.raises(ValidationError, match="agent_budget_s .* must not exceed turn_deadline_s"):
        _hosted(agent_budget_s=120.0, turn_deadline_s=90.0)


def test_an_agent_budget_equal_to_the_turn_is_allowed() -> None:
    assert _hosted(agent_budget_s=90.0, turn_deadline_s=90.0).agent_budget_s == 90.0


def test_a_hosted_turn_is_capped_at_180_seconds() -> None:
    assert HOSTED_TURN_DEADLINE_CAP_S == 180.0
    assert _hosted(turn_deadline_s=180.0).turn_deadline_s == 180.0
    with pytest.raises(ValidationError, match="must not exceed 180"):
        _hosted(turn_deadline_s=181.0)


@pytest.mark.parametrize(
    ("name", "bounds"),
    [("groq", (90.0, 30.0, 50.0)), ("xai", (120.0, 30.0, 90.0))],
)
def test_the_hosted_defaults_leave_the_agent_the_turn_less_the_plan(
    name: str, bounds: tuple[float, float, float]
) -> None:
    info = default_llm_providers()[name]
    assert (info.turn_deadline_s, info.planner_timeout_s, info.agent_budget_s) == bounds
    assert info.agent_budget_s <= info.turn_deadline_s - info.planner_timeout_s


def test_local_keeps_its_cpu_sized_bounds() -> None:
    local = default_llm_providers()["local"]
    assert (local.turn_deadline_s, local.planner_timeout_s, local.agent_budget_s) == (
        300.0,
        120.0,
        300.0,
    )


# --- reasoning effort in the catalog ------------------------------------------


# The models these efforts were read for; a later one brings its own.
WITH_EFFORT = {
    "groq": ("openai/gpt-oss-120b", "openai/gpt-oss-20b"),
    "xai": ("grok-4.7", "grok-4.6", "grok-4.5", "grok-4.3"),
}


def test_the_groq_and_xai_models_that_take_an_effort_default_to_low() -> None:
    catalog = default_model_catalog()
    for provider, models in WITH_EFFORT.items():
        for model in models:
            assert catalog[provider][model].default_reasoning_effort == "low", model
    for model in ("grok-4.20-0309-reasoning", "grok-4.20-0309-non-reasoning"):
        assert not catalog["xai"][model].supports_reasoning_effort, model


def test_no_non_reasoning_model_takes_an_effort() -> None:
    for models in default_model_catalog().values():
        for model, entry in models.items():
            if "non-reasoning" in model or not entry.reasoning:
                assert not entry.supports_reasoning_effort, model


def test_grok_4_3_does_not_take_high() -> None:
    entry = default_model_catalog()["xai"]["grok-4.3"]
    assert entry.accepts_reasoning_effort("medium")
    assert not entry.accepts_reasoning_effort("high")


@pytest.mark.parametrize(
    "fields",
    [
        {"default_reasoning_effort": "low"},  # without supports_reasoning_effort
        {
            "supports_reasoning_effort": True,
            "reasoning_efforts": ("low",),
            "default_reasoning_effort": "high",
        },
    ],
)
def test_a_default_effort_the_model_does_not_take_is_refused(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ModelCapabilities(supports_structured_output=True, **fields)


# -- Anthropic (JA-126) ---------------------------------------------------------


def test_anthropic_starts_at_groq_s_timeouts_with_its_key_server_side_only() -> None:
    anthropic = default_llm_providers()["anthropic"]
    assert anthropic.label == "Anthropic"
    assert anthropic.needs_key is True
    assert (anthropic.turn_deadline_s, anthropic.planner_timeout_s, anthropic.agent_budget_s) == (
        90.0,
        30.0,
        50.0,
    )
    # No UI key entry; only the catalog's models are taken from its list.
    assert anthropic.key_entry is False and anthropic.catalog_only is True
    assert all(
        default_llm_providers()[name].key_entry and not default_llm_providers()[name].catalog_only
        for name in ("local", "groq", "xai")
    )


def test_the_claude_models_take_every_effort_and_default_to_low() -> None:
    catalog = default_model_catalog()["anthropic"]
    claude = {
        model: catalog[model]
        for model in (
            "claude-sonnet-5-6",
            "claude-haiku-5-5",
            "claude-opus-5-6",
            "claude-fable-5-2",
        )
    }
    for entry in claude.values():
        assert entry.supports_structured_output and entry.supports_reasoning_effort
        assert entry.reasoning_efforts == ("low", "medium", "high", "xhigh", "max")
        assert entry.default_reasoning_effort == "low"
        assert entry.input_price_per_mtok and entry.output_price_per_mtok
    # Sonnet and Haiku on by default; Opus and Fable behind the cost flag.
    assert {model for model, entry in claude.items() if entry.cost_gated} == {
        "claude-opus-5-6",
        "claude-fable-5-2",
    }


def test_groq_and_xai_still_take_only_low_medium_high() -> None:
    catalog = default_model_catalog()
    for provider, models in WITH_EFFORT.items():
        for model in models:
            assert not catalog[provider][model].accepts_reasoning_effort("xhigh")
            assert not catalog[provider][model].accepts_reasoning_effort("max")


# -- the spec file (JA-127) -------------------------------------------------------


def _write(tmp_path: Path, change: Callable[[dict[str, Any]], None]) -> Path:
    """The shipped spec with one change, as a file of its own."""

    data = yaml.safe_load(SPEC_FILE.read_text())
    change(data)
    path = tmp_path / "providers.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def _entry(data: dict[str, Any], provider: str) -> dict[str, Any]:
    return next(entry for entry in data["providers"] if entry["id"] == provider)


BAD_SPECS: dict[str, tuple[Callable[[dict[str, Any]], Any], str]] = {
    "a misspelt field": (
        lambda d: _entry(d, "groq").update(turn_deadline=60),
        r"providers\.groq\.turn_deadline: Extra inputs",
    ),
    "a misspelt model field": (
        lambda d: _entry(d, "xai")["models"][0].update(context=1),
        r"providers\.xai\.models\.grok-4\.7\.context: Extra inputs",
    ),
    "an agent budget over the turn": (
        lambda d: _entry(d, "groq").update(agent_budget_s=91),
        r"agent_budget_s \(91\) must not exceed turn_deadline_s \(90\)",
    ),
    "a hosted turn over the cap": (
        lambda d: _entry(d, "groq").update(turn_deadline_s=181),
        r"must not exceed 180 for a hosted provider",
    ),
    "a provider listed twice": (
        lambda d: d["providers"].append(_entry(d, "groq")),
        "providers listed twice: groq",
    ),
    "a model listed twice": (
        lambda d: _entry(d, "groq")["models"].append(_entry(d, "groq")["models"][0]),
        "models listed twice: openai/gpt-oss-120b",
    ),
    "a default model it doesn't list": (
        lambda d: _entry(d, "groq").update(default_model="nope"),
        "default_model 'nope' is not in models",
    ),
    "a model called latest": (
        lambda d: _entry(d, "groq")["models"].append(
            {"id": "latest", "context_window": 1, "max_output_tokens": 1}
        ),
        "'latest' is reserved",
    ),
    "no local provider": (
        lambda d: d["providers"].remove(_entry(d, "local")),
        "a keyless provider 'local' is required",
    ),
    "an unknown failover provider": (
        lambda d: d["defaults"].update(planner_failover_provider="nope"),
        "planner_failover_provider: 'nope' is not one of the providers with a key",
    ),
    "an unknown judge model": (
        lambda d: d["defaults"]["internal"].update(judge_model="nope"),
        "judge_model: 'nope' is not a model of 'groq'",
    ),
    "an id the database can't hold": (
        lambda d: _entry(d, "xai").update(id="Not An Id"),
        r"providers\.Not An Id\.id: String should match",
    ),
}


@pytest.mark.parametrize("name", BAD_SPECS)
def test_a_bad_spec_says_where_and_what(name: str, tmp_path: Path) -> None:
    change, message = BAD_SPECS[name]
    path = _write(tmp_path, change)
    with pytest.raises(LLMSpecError, match=message) as error:
        load_llm_spec(path)
    assert str(path) in str(error.value)


def test_a_missing_or_unreadable_spec_file_is_named(tmp_path: Path) -> None:
    with pytest.raises(LLMSpecError, match="missing.yaml"):
        load_llm_spec(tmp_path / "missing.yaml")
    broken = tmp_path / "broken.yaml"
    broken.write_text("providers: [")
    with pytest.raises(LLMSpecError, match="broken.yaml"):
        load_llm_spec(broken)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda d: _entry(d, "xai").update(adapter="nope"),
            r"'xai': unknown adapter 'nope' \(known: anthropic, ollama, openai_compatible\)",
        ),
        (
            lambda d: _entry(d, "xai").update(options={"max_token_param": "x"}),
            r"'xai': options for adapter 'openai_compatible': max_token_param: Extra inputs",
        ),
    ],
)
def test_an_unknown_adapter_or_option_stops_startup(
    change: Callable[[dict[str, Any]], None],
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(SPEC_FILE_ENV, str(_write(tmp_path, change)))
    with pytest.raises(ClientConfigurationError, match=message):
        build_llm_resolver(settings=Settings(), credentials=StaticCredentialStore())


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"extra_headers": {"X-Api-Key": "hidden-value"}}, r"providers\.xai.*'X-Api-Key' can't be"),
        ({"extra_headers": {"X-Retries": 3}}, r"providers\.xai\.extra_headers\.X-Retries.*string"),
        ({"validate_url": "https://elsewhere.test/me"}, r"providers\.xai.*must be on base_url's"),
    ],
)
def test_a_bad_header_or_validate_url_stops_startup(
    fields: dict[str, Any], message: str, tmp_path: Path
) -> None:
    path = _write(tmp_path, lambda data: _entry(data, "xai").update(fields))
    with pytest.raises(LLMSpecError, match=message) as error:
        load_llm_spec(path)
    assert "hidden-value" not in str(error.value)


def test_a_base_url_moved_by_its_env_var_takes_the_validate_url_s_host_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def change(data: dict[str, Any]) -> None:
        _entry(data, "groq")["validate_url"] = "https://api.groq.com/me"

    monkeypatch.setenv(SPEC_FILE_ENV, str(_write(tmp_path, change)))
    build_llm_resolver(settings=Settings(), credentials=StaticCredentialStore())
    monkeypatch.setenv("GROQ_BASE_URL", "https://proxy.test")
    with pytest.raises(ClientConfigurationError, match=r"'groq': .*base_url's host \(proxy.test\)"):
        build_llm_resolver(settings=Settings(), credentials=StaticCredentialStore())


def test_a_model_switched_off_or_kept_to_one_role(tmp_path: Path) -> None:
    def change(data: dict[str, Any]) -> None:
        first, second = _entry(data, "groq")["models"][:2]
        first["enabled"] = False
        second["roles"] = ["query"]

    models = {m.id: m for m in load_llm_spec(_write(tmp_path, change)).entry("groq").models}
    off, answers = models["openai/gpt-oss-120b"], models["openai/gpt-oss-20b"]
    assert not any(off.serves(role) for role in LLMRoleEnum)
    assert [role for role in LLMRoleEnum if answers.serves(role)] == [LLMRoleEnum.QUERY]


# -- JA-124's rules, in the loader, for every provider ------------------------------

PROVIDERS = load_llm_spec(SPEC_FILE).providers
HOSTED = [entry.id for entry in PROVIDERS if entry.needs_key]


@pytest.mark.parametrize("provider", [entry.id for entry in PROVIDERS])
def test_no_provider_s_agent_budget_may_exceed_its_turn(provider: str, tmp_path: Path) -> None:
    def change(data: dict[str, Any]) -> None:
        entry = _entry(data, provider)
        entry["agent_budget_s"] = entry["turn_deadline_s"] + 1

    with pytest.raises(LLMSpecError, match=rf"providers\.{provider}: .*must not exceed turn_dead"):
        load_llm_spec(_write(tmp_path, change))


@pytest.mark.parametrize("provider", HOSTED)
def test_no_hosted_provider_s_turn_may_exceed_180_seconds(provider: str, tmp_path: Path) -> None:
    path = _write(tmp_path, lambda d: _entry(d, provider).update(turn_deadline_s=181))
    with pytest.raises(LLMSpecError, match=rf"providers\.{provider}: .*180 for a hosted provider"):
        load_llm_spec(path)


@pytest.mark.parametrize("provider", HOSTED)
def test_the_llm_providers_overlay_is_held_to_the_same_rules(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for tuned in ({"turn_deadline_s": 181}, {"agent_budget_s": 179}):
        monkeypatch.setenv("LLM_PROVIDERS", json.dumps({"local": {}, provider: tuned}))
        with pytest.raises(ValidationError, match="must not exceed"):
            Settings()


# -- base_url_env ----------------------------------------------------------------


def test_an_env_var_replaces_the_base_url_of_any_provider_that_names_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    named = {entry.id: entry.base_url_env for entry in PROVIDERS if entry.base_url_env}
    assert named["groq"] == "GROQ_BASE_URL"
    for provider, variable in named.items():
        assert Settings().llm.base_url_for(provider) == default_llm_providers()[provider].base_url
        monkeypatch.setenv(variable, f"https://{provider}.proxy.test")
        assert Settings().llm.base_url_for(provider) == f"https://{provider}.proxy.test"


def test_only_a_provider_we_host_is_exempt_from_the_quota() -> None:
    assert Settings().llm.quota_exempt_providers == {"local"}

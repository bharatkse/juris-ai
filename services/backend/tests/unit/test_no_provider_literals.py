"""
Provider and model ids live in the provider spec (config/llm_providers.yaml),
the adapters and the tests, nowhere else: a new provider or model must need
no other change (docs/llm/ONBOARDING_PROVIDER.md). This scans the backend's
source and scripts, and the web client's source, for them.

In Python: string literals (not docstrings) and identifiers. In TypeScript:
the code with its comments taken out. ``local`` is the one reserved id (the
keyless provider every role falls back to): the backend has
core.llm_models.LOCAL_PROVIDER for it, and the web client may not name it in
its models feature.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from config.llm_providers import SPEC_FILE, load_llm_spec
from core.llm_models import LOCAL_PROVIDER

BACKEND = Path(__file__).resolve().parents[2]
WEB = BACKEND.parents[1] / "clients" / "web" / "src"

SPEC = load_llm_spec(SPEC_FILE)
PROVIDERS = tuple(name for name in SPEC.provider_ids if name != LOCAL_PROVIDER)
MODELS = tuple(model.id for entry in SPEC.providers for model in entry.models)

# A provider id as a word ("groq", GROQ_API_KEY, GroqClient), a model id as it is.
_WORDS = "|".join(re.escape(name) for name in PROVIDERS)
PROVIDER = re.compile(rf"(?<![a-z])(?:{_WORDS})(?![a-z])", re.IGNORECASE)
CAMEL = re.compile("|".join(name.capitalize() for name in PROVIDERS))
MODEL = re.compile("|".join(re.escape(name) for name in MODELS))

# The adapters know their provider's API. Only the files that register one: the
# code they share (http_client.py, registry.py, retry.py, ...) is scanned.
ADAPTERS = "src/adapters/clients/llm/"
# Scripts that measured one provider, kept to reproduce their numbers.
ALLOWED_FILES = {"scripts/python/eval_agent_decisions.py"}


def _named(text: str) -> str | None:
    found = PROVIDER.search(text) or CAMEL.search(text) or MODEL.search(text)
    return found.group() if found else None


def _docstrings(tree: ast.AST) -> set[int]:
    """The ids of the string nodes that stand alone as a statement."""

    return {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }


def _python_names(source: str) -> Iterator[tuple[int, str]]:
    tree = ast.parse(source)
    skipped = _docstrings(tree)
    for node in ast.walk(tree):
        texts: list[str | None] = []
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in skipped:
                texts.append(node.value)
        elif isinstance(node, ast.Name):
            texts.append(node.id)
        elif isinstance(node, ast.Attribute):
            texts.append(node.attr)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            texts.append(node.name)
        elif isinstance(node, ast.arg | ast.keyword):
            texts.append(node.arg)
        elif isinstance(node, ast.ImportFrom):
            texts.append(node.module)
        elif isinstance(node, ast.alias):
            texts.append(node.name)
        for text in texts:
            name = _named(text) if text else None
            if name is not None:
                yield getattr(node, "lineno", 0), name


def _python_files() -> list[Path]:
    files = []
    for path in sorted([*BACKEND.glob("src/**/*.py"), *BACKEND.glob("scripts/**/*.py")]):
        name = path.relative_to(BACKEND).as_posix()
        adapter = name.startswith(ADAPTERS) and "\n@register_adapter(" in path.read_text("utf-8")
        if not adapter and name not in ALLOWED_FILES:
            files.append(path)
    return files


def _without_comments(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group().count("\n"), source, flags=re.S)
    return re.sub(r"(?<!:)//.*", "", source)


def _web_files() -> list[Path]:
    return [
        path
        for path in sorted([*WEB.glob("**/*.ts"), *WEB.glob("**/*.tsx")])
        if ".test." not in path.name and path.name != "openapi.d.ts"
    ]


def test_no_backend_code_names_a_provider_or_a_model() -> None:
    files = _python_files()
    assert len(files) > 300, "the scan found too few files"
    hits = [
        f"{path.relative_to(BACKEND)}:{line}: {name}"
        for path in files
        for line, name in _python_names(path.read_text(encoding="utf-8"))
    ]
    assert not hits, "put these in config/llm_providers.yaml:\n" + "\n".join(hits)


def _web_hits(pattern: re.Pattern[str] | None, files: list[Path]) -> list[str]:
    hits = []
    for path in files:
        lines = _without_comments(path.read_text(encoding="utf-8")).splitlines()
        for number, line in enumerate(lines, start=1):
            found = pattern.search(line) if pattern is not None else None
            name = found.group() if found else (_named(line) if pattern is None else None)
            if name:
                hits.append(f"{path.relative_to(WEB)}:{number}: {name}")
    return hits


@pytest.mark.skipif(not WEB.exists(), reason="the web client isn't in this checkout")
def test_the_web_client_names_no_provider_or_model() -> None:
    files = _web_files()
    assert len(files) > 100, "the scan found too few files"
    hits = _web_hits(None, files)
    models = [path for path in files if "features/models" in path.as_posix()]
    assert models
    hits += _web_hits(re.compile(rf"[\"'`]{LOCAL_PROVIDER}[\"'`]"), models)
    assert not hits, "the settings API gives these (label, hint, ...):\n" + "\n".join(hits)


@pytest.mark.parametrize(
    "source",
    [
        'if provider == "groq": pass',
        "client = GroqClient()",
        "key = settings.XAI_API_KEY",
        "from adapters.clients.llm.anthropic import x",
        'MODEL = "openai/gpt-oss-120b"',
        'f"{base}/claude-opus-5-6"',
    ],
)
def test_the_scan_finds_a_name(source: str) -> None:
    assert list(_python_names(source))


@pytest.mark.parametrize(
    "source",
    ['"""Groq is measured here."""', "# groq\nx = 1", 'x = "local"', 'kind = "maximum"'],
)
def test_the_scan_skips_comments_docstrings_and_other_words(source: str) -> None:
    assert not list(_python_names(source))

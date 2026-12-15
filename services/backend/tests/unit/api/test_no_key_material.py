"""
No API schema carries a stored key's ciphertext or nonce: every field of
every model in the OpenAPI document (every request and response body,
nested models included) and every Pydantic model in api.schemas is checked
for the column names that hold them. A key's status is its last 4
characters and its version, nothing more.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import BaseModel

import api.schemas
from adapters.persistence.sqlalchemy.models.llm_provider_setting import LLMProviderSetting
from main import app

KEY_MATERIAL = frozenset({"encrypted_api_key", "api_key_nonce"})


def _property_names(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        yield from node.get("properties") or {}
        for value in node.values():
            yield from _property_names(value)
    elif isinstance(node, list):
        for value in node:
            yield from _property_names(value)


def _schema_models() -> list[type[BaseModel]]:
    models: list[type[BaseModel]] = []
    for module_info in pkgutil.iter_modules(api.schemas.__path__, "api.schemas."):
        module = importlib.import_module(module_info.name)
        models += [
            obj
            for obj in vars(module).values()
            if inspect.isclass(obj)
            and issubclass(obj, BaseModel)
            and obj.__module__ == module.__name__
        ]
    return models


def test_the_key_material_columns_are_the_ones_checked() -> None:
    """If the columns are renamed, this test must follow them."""

    assert KEY_MATERIAL <= set(LLMProviderSetting.__table__.columns.keys())


def test_no_openapi_schema_names_key_material() -> None:
    names = set(_property_names(app.openapi()))

    assert names, "the walk found no properties; the check would be vacuous"
    assert not names & KEY_MATERIAL


@pytest.mark.parametrize("model", _schema_models(), ids=lambda m: f"{m.__module__}.{m.__name__}")
def test_no_api_schema_model_has_a_key_material_field(model: type[BaseModel]) -> None:
    names = set(model.model_fields) | set(_property_names(model.model_json_schema()))

    assert not names & KEY_MATERIAL


def test_the_row_repr_shows_no_key_material() -> None:
    row = LLMProviderSetting(
        owner_user_id="user_x",
        provider="xai",
        encrypted_api_key=b"ciphertext-canary",
        api_key_nonce=b"nonce-canary",
        api_key_version=1,
        api_key_fingerprint="WXYZ",
    )

    text = repr(row)

    assert "canary" not in text
    assert not any(name in text for name in KEY_MATERIAL)

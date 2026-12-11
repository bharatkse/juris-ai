"""
The OpenAPI document, adjusted to match what the API actually sends.

Routes return ``ApiResponse``, which serializes its envelope with
``exclude_none=True``: a field whose value is ``None`` is left out of the
JSON, and every other field is always there. Pydantic's schema instead
marks a field required when it has no default, nullable or not. So for
every object schema reachable from an ``application/json`` response:

- a field that can't be null is **required** (it is always sent), and
- a field that can be null is **optional** (it is omitted when null).

``text/event-stream`` events are serialized with their nulls; a schema
used only there is left as Pydantic generated it. A schema shared by both
(e.g. ``Citation``) gets the JSON rule, which is the looser of the two and
so true of both.

Request schemas are never touched. ``make openapi-dump`` writes this
document for the web client (``clients/web/openapi/openapi.json``).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

_REF_PREFIX = "#/components/schemas/"
_JSON = "application/json"


def build_openapi(app: FastAPI) -> dict[str, Any]:
    """
    The app's OpenAPI document, generated once and cached on the app.
    """

    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    match_required_to_wire(schema)
    app.openapi_schema = schema
    return schema


def match_required_to_wire(schema: dict[str, Any]) -> None:
    """
    Rewrite ``required`` on JSON response schemas (see the module doc).
    """

    components = schema.get("components", {}).get("schemas", {})
    for name in sorted(_json_response_schemas(schema, components)):
        definition = components[name]
        properties = definition.get("properties")
        if not properties:
            continue

        required = [key for key, prop in properties.items() if not _nullable(prop)]
        if required:
            definition["required"] = required
        else:
            definition.pop("required", None)


def _json_response_schemas(
    schema: dict[str, Any],
    components: dict[str, Any],
) -> set[str]:
    roots: list[Any] = []
    for operations in schema.get("paths", {}).values():
        for operation in operations.values():
            for response in operation.get("responses", {}).values():
                media = response.get("content", {}).get(_JSON)
                if media and "schema" in media:
                    roots.append(media["schema"])

    seen: set[str] = set()
    pending = [name for root in roots for name in _refs(root)]
    while pending:
        name = pending.pop()
        if name in seen or name not in components:
            continue
        seen.add(name)
        pending.extend(_refs(components[name]))
    return seen


def _refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith(_REF_PREFIX):
            yield ref.removeprefix(_REF_PREFIX)
        for value in node.values():
            yield from _refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs(value)


def _nullable(prop: dict[str, Any]) -> bool:
    if prop.get("type") == "null" or prop.get("nullable") is True:
        return True
    return any(
        _nullable(option)
        for key in ("anyOf", "oneOf")
        for option in prop.get(key, [])
        if isinstance(option, dict)
    )

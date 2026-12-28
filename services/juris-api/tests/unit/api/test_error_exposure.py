"""
What an error response may show with DEBUG off: the code and a message
written for the client, never a host, URL, env var name, file path or
exception text (api/exception_handlers.py). The full error is logged.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

import core.exceptions
from api.exception_handlers import (
    GENERIC_ERROR_MESSAGE,
    GENERIC_MESSAGES,
    looks_internal,
    public_error,
    register_exception_handlers,
)
from core.exceptions.base import AppError
from core.exceptions.client import ClientConnectionError, ClientRateLimitError
from core.exceptions.settings import SettingLockedError

# The message the web client was shown when the planner's Ollama was down.
OLLAMA_MESSAGE = (
    "Cannot reach Ollama at http://ollama:11434. Start the Ollama service, "
    "or set GROQ_API_KEY in .env."
)
OLLAMA_PARTS = ("Ollama", "ollama:11434", "http://", "GROQ_API_KEY", ".env")


@pytest.mark.parametrize(
    "text",
    [
        OLLAMA_MESSAGE,
        "see https://console.groq.com/keys",
        "connect to localhost:8001 failed",
        "postgres:5432 refused the connection",
        "upstream 10.0.3.7 timed out",
        "GROQ_API_KEY is not set",
        "check RUNTIME_SETTINGS_LOCKED",
        "could not read .env",
        "File '/app/src/adapters/clients/http.py', line 9",
        "Traceback (most recent call last):",
        "ValueError: bad input",
        "raised httpx.ConnectError",
    ],
)
def test_looks_internal_catches_internals(text: str) -> None:
    assert looks_internal(text)


@pytest.mark.parametrize(
    "text",
    [
        "Invalid email or password",
        "Conversation not found.",
        "Setting 'rag.enabled' is locked by this deployment's configuration and can't be changed here.",
        "Planning did not finish within 8 seconds. Please try again.",
        "Too many settings changes. Try again in 30 seconds.",
        "Execution plan has 12 steps; at most 8 are allowed.",
        "Only PDF, DOCX and TXT files are supported (application/pdf, text/plain).",
        "The meeting is at 10:30.",
        "Document search isn't enabled in this deployment.",
    ],
)
def test_looks_internal_lets_client_copy_through(text: str) -> None:
    assert not looks_internal(text)


def _app_error_classes() -> Iterator[type[AppError]]:
    for module in pkgutil.iter_modules(core.exceptions.__path__):
        importlib.import_module(f"core.exceptions.{module.name}")
    pending: list[type[AppError]] = [AppError]
    while pending:
        cls = pending.pop()
        yield cls
        pending.extend(cls.__subclasses__())


def test_no_default_message_names_internals() -> None:
    leaking = {
        f"{cls.__module__}.{cls.__qualname__}": cls.default_message
        for cls in _app_error_classes()
        if cls.__module__.startswith("core.") and looks_internal(cls.default_message)
    }
    assert leaking == {}


def test_a_client_error_with_internal_text_gets_a_generic_message() -> None:
    exc = AppError(
        OLLAMA_MESSAGE,
        status_code=400,
        error_code="CUSTOM_ERROR",
        details={"base_url": "http://ollama:11434"},
    )

    error = public_error(exc, request_id="req-1", debug=False)

    assert error.code == "CUSTOM_ERROR"
    assert error.message == GENERIC_MESSAGES[400]
    assert error.details is None
    assert not any(part in error.model_dump_json() for part in OLLAMA_PARTS)


def test_internal_text_in_details_alone_hides_message_and_details() -> None:
    exc = AppError(
        "That value is invalid.",
        status_code=422,
        error_code="CUSTOM_INVALID",
        details={"hint": "the server at 10.0.3.7 refused"},
    )

    error = public_error(exc, request_id=None, debug=False)

    assert error.message == GENERIC_MESSAGES[422]
    assert error.details is None


def test_category_labels_in_details_are_kept() -> None:
    exc = AppError(
        "This memory can't be saved: it reads as an instruction to the assistant.",
        status_code=422,
        error_code="MEMORY_CONTENT_REJECTED",
        details={"reasons": ["heuristic:ROLE_REASSIGNMENT", "IN_PAN"]},
    )

    error = public_error(exc, request_id=None, debug=False)

    assert error.message == exc.message
    assert error.details == {"reasons": ["heuristic:ROLE_REASSIGNMENT", "IN_PAN"]}


def test_a_providers_4xx_is_never_relayed_with_debug_off() -> None:
    exc = ClientRateLimitError("Groq: rate limit reached for org on tokens per minute")

    error = public_error(exc, request_id=None, debug=False)

    assert error.code == "CLIENT_RATE_LIMIT_ERROR"
    assert error.message == GENERIC_MESSAGES[429]


def test_a_providers_5xx_is_generic_in_both_modes() -> None:
    exc = ClientConnectionError(OLLAMA_MESSAGE)

    for debug in (False, True):
        error = public_error(exc, request_id=None, debug=debug)
        assert error.code == "CLIENT_CONNECTION_ERROR"
        assert error.message == GENERIC_ERROR_MESSAGE


def test_an_exposed_5xx_message_is_checked_too() -> None:
    class Exposed(AppError):
        status_code = 503
        error_code = "EXPOSED_UNAVAILABLE"
        expose_message = True

    assert public_error(Exposed("Try again shortly."), request_id=None, debug=False).message == (
        "Try again shortly."
    )
    leaked = public_error(
        Exposed("Start the service at localhost:11434."), request_id=None, debug=False
    )
    assert leaked.message == GENERIC_ERROR_MESSAGE


def test_debug_on_shows_the_real_message() -> None:
    exc = ClientRateLimitError("Groq: rate limit reached")
    assert public_error(exc, request_id=None, debug=True).message == "Groq: rate limit reached"

    exc_4xx = AppError(OLLAMA_MESSAGE, status_code=400, error_code="CUSTOM_ERROR")
    assert public_error(exc_4xx, request_id=None, debug=True).message == OLLAMA_MESSAGE


def test_a_locked_setting_keeps_its_message() -> None:
    error = public_error(SettingLockedError(key="rag.enabled"), request_id=None, debug=False)

    assert error.code == "SETTINGS_KEY_LOCKED"
    assert "locked" in error.message
    assert error.details == {"key": "rag.enabled"}


# ---------------------------------------------------------------------------
# HTTPException and request validation get the same envelope.
# ---------------------------------------------------------------------------


class _Body(BaseModel):
    name: str
    count: int


def _client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/unauthorized")
    async def unauthorized() -> None:
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.get("/leaky")
    async def leaky() -> None:
        raise HTTPException(status_code=400, detail=OLLAMA_MESSAGE)

    @app.get("/server")
    async def server() -> None:
        raise HTTPException(status_code=500, detail="Authentication failed")

    @app.post("/items")
    async def items(body: _Body) -> _Body:
        return body

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _debug_off() -> Iterator[None]:
    with patch("api.exception_handlers._debug", return_value=False):
        yield


def test_http_exception_gets_the_envelope_and_keeps_headers() -> None:
    response = _client().get("/unauthorized")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    body = response.json()
    assert body["success"] is False
    assert body["error"] == {"code": "UNAUTHORIZED", "message": "Invalid email or password"}
    assert "detail" not in body


def test_http_exception_with_internal_text_gets_a_generic_message() -> None:
    response = _client().get("/leaky")

    assert response.status_code == 400
    assert response.json()["error"] == {"code": "BAD_REQUEST", "message": GENERIC_MESSAGES[400]}
    assert not any(part in response.text for part in OLLAMA_PARTS)


def test_http_exception_5xx_detail_is_never_shown() -> None:
    response = _client().get("/server")

    assert response.status_code == 500
    assert response.json()["error"] == {
        "code": "INTERNAL_SERVER_ERROR",
        "message": GENERIC_ERROR_MESSAGE,
    }


def test_unknown_path_and_method_get_codes() -> None:
    client = _client()

    missing = client.get("/no-such-path")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

    wrong_method = client.delete("/items")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


def test_validation_errors_name_fields_without_echoing_input() -> None:
    secret = "do-not-echo-this-value"
    response = _client().post("/items", json={"name": 1, "count": secret})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["message"] == GENERIC_MESSAGES[422]
    fields = body["error"]["details"]["fields"]
    assert set(fields) == {"name", "count"}
    assert all(isinstance(message, str) for messages in fields.values() for message in messages)
    assert secret not in response.text
    assert "detail" not in body

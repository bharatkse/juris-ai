"""
What logs and traces may say about an exception.

A database error's text carries the values of the statement that failed
("Key (email)=(...) already exists", "invalid input for query argument
$1: ..."), a validation error's text carries the rejected input, and an
HTTP status error's text carries the URL with its query string. Those are
replaced by what identifies the problem: the error type with its SQLSTATE
and constraint, the failing fields, or the status and host.

Any other error gives its type and a code (`error_code`, `errno`), not its
message: nobody can tell what the message of an unknown type holds. Its
message is kept only when its class says so (`log_safe = True`, set on that
class itself) or when it is an AppError's own `default_message`.

Used by the log formatters, `tracing.record_exception()` and anything that
puts an exception's text into a log field.
"""

from __future__ import annotations

import re
import traceback
from collections.abc import Iterator
from types import TracebackType

import httpx
from pydantic import ValidationError

from core.exceptions.base import AppError
from core.exceptions.client import ClientError

_DATABASE_PACKAGES = frozenset({"sqlalchemy", "asyncpg", "psycopg", "psycopg_pool", "sqlite3"})
_DATABASE_FIELDS = ("sqlstate", "constraint_name", "table_name", "column_name")

# A field name. Anything else in a validation error's location is a key of the
# rejected input.
_NAME = re.compile(r"[A-Za-z_]\w{0,63}")

ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None] | tuple[None, None, None]


def is_database_error(exc: BaseException) -> bool:
    return any(cls.__module__.split(".", 1)[0] in _DATABASE_PACKAGES for cls in type(exc).__mro__)


def error_text(exc: BaseException) -> str:
    """The exception's type and text, without the values it was raised about."""

    name = type(exc).__name__
    text = _safe_text(exc)
    return f"{name}: {text}" if text else name


def exception_traceback(exc: BaseException) -> str:
    """
    The usual traceback, chained exceptions included, with `error_text()`
    for each exception. Source lines are code, not values, so they stay.
    """

    return "".join(_chain(exc, seen=set(), below_database=False)).rstrip("\n")


def _safe_text(exc: BaseException) -> str:
    if is_database_error(exc):
        return ", ".join(_database_details(exc))
    if isinstance(exc, ValidationError):
        problems = "; ".join(
            f"{_field(error['loc'], error['type'])} ({error['type']})"
            for error in exc.errors(include_url=False, include_context=False, include_input=False)
        )
        return f"{exc.error_count()} invalid field(s): {problems}"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code} from {exc.request.url.host}"
    if isinstance(exc, BaseExceptionGroup):
        return f"{len(exc.exceptions)} error(s)"
    # On the class itself: a subclass may put anything in its message.
    if type(exc).__dict__.get("log_safe") is True:
        return str(exc)
    if isinstance(exc, ClientError) and exc.provider_detail is not None:
        # Built from the provider, status, type and request id only.
        return exc.provider_detail.summary()
    if isinstance(exc, AppError):
        if exc.message == type(exc).default_message:
            return exc.message
        return f"error_code={exc.error_code}"
    if isinstance(exc, OSError) and exc.errno is not None:
        return f"errno={exc.errno}"
    return ""


def _field(loc: tuple[int | str, ...], error_type: str) -> str:
    parts = [
        str(part) if isinstance(part, int) or _NAME.fullmatch(part) else "(key)" for part in loc
    ]
    if error_type == "extra_forbidden" and parts:
        parts[-1] = "(unknown field)"
    return ".".join(parts) or "(root)"


def _database_details(exc: BaseException) -> Iterator[str]:
    """SQLSTATE, constraint, table and column: names from the schema, never values."""

    driver = getattr(exc, "orig", None)
    sources = [exc, driver, getattr(driver, "__cause__", None)]
    sources += [getattr(source, "diag", None) for source in sources]
    for field in _DATABASE_FIELDS:
        for source in sources:
            value = getattr(source, field, None)
            if isinstance(value, str) and value:
                yield f"{field}={value}"
                break


def _chain(exc: BaseException, *, seen: set[int], below_database: bool) -> Iterator[str]:
    seen.add(id(exc))
    # What caused a database error is the driver's own error, or the
    # conversion that failed on the value.
    database = below_database or is_database_error(exc)

    cause, context = exc.__cause__, exc.__context__
    if cause is not None and id(cause) not in seen:
        yield from _chain(cause, seen=seen, below_database=database)
        yield "\nThe above exception was the direct cause of the following exception:\n\n"
    elif (
        cause is None
        and context is not None
        and not exc.__suppress_context__
        and id(context) not in seen
    ):
        yield from _chain(context, seen=seen, below_database=database)
        yield "\nDuring handling of the above exception, another exception occurred:\n\n"

    if exc.__traceback__ is not None:
        yield "Traceback (most recent call last):\n"
        yield from traceback.format_tb(exc.__traceback__)
    hidden = below_database and not is_database_error(exc)
    yield f"{type(exc).__name__ if hidden else error_text(exc)}\n"

    if isinstance(exc, BaseExceptionGroup):
        for inner in exc.exceptions:
            if id(inner) not in seen:
                yield "\nIn the group above:\n\n"
                yield from _chain(inner, seen=seen, below_database=database)

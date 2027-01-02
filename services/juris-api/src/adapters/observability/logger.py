"""
Structured logging system.
All modules call `get_logger(__name__)` to get their own logger.
"""

from __future__ import annotations

import copy
import json
import logging
import logging.handlers
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from opentelemetry import trace

from adapters.observability.error_text import ExcInfo, error_text, exception_traceback


class _SafeErrorsFormatter(logging.Formatter):
    """
    Writes exceptions without the values they were raised about
    (`error_text.py`), wherever they are: the traceback, a message argument
    or an extra field.
    """

    def format(self, record: logging.LogRecord) -> str:
        # On a copy: another handler formats the same record.
        record = copy.copy(record)
        if isinstance(record.args, tuple):
            record.args = tuple(_safe_value(arg) for arg in record.args)
        for key, value in record.__dict__.items():
            if isinstance(value, BaseException):
                record.__dict__[key] = error_text(value)
        # Text another handler's formatter may have cached on the record.
        record.exc_text = None
        record.__dict__.pop("message", None)
        return self._write(record)

    def _write(self, record: logging.LogRecord) -> str:
        return super().format(record)

    def formatException(self, ei: ExcInfo) -> str:  # noqa: N802
        return exception_traceback(ei[1]) if ei[1] is not None else ""


def _safe_value(value: Any) -> Any:
    return error_text(value) if isinstance(value, BaseException) else value


class _JsonFormatter(_SafeErrorsFormatter):
    """Emit each log record as a single JSON line."""

    def _write(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
            "message": record.getMessage(),
        }

        # The request's trace, so every line of one turn (LLM calls,
        # retries, retrieval) can be found together, and in Tempo; most
        # lines carry no request id of their own.
        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            payload["trace_id"] = format(span_context.trace_id, "032x")

        # Exception info
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        # Include extra fields safely
        standard_attrs = logging.LogRecord(
            name="", level=0, pathname="", lineno=0, msg="", args=(), exc_info=None
        ).__dict__.keys()

        extras = {k: v for k, v in record.__dict__.items() if k not in standard_attrs}

        if extras:
            payload["extra"] = extras

        return json.dumps(payload, ensure_ascii=False)


class _TextFormatter(_SafeErrorsFormatter):
    """Human-readable formatter for development."""

    FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s"
    DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

    def __init__(self) -> None:
        super().__init__(fmt=self.FORMAT, datefmt=self.DATE_FORMAT)


def _build_formatter(fmt: str) -> logging.Formatter:
    if fmt == "json":
        return _JsonFormatter()
    return _TextFormatter()


def setup_logging(
    level: str = "INFO",
    fmt: str = "json",
    log_file: str = "./logs/app.log",
    max_mb: int = 100,
    backup_count: int = 5,
) -> None:
    """
    Call once at application startup (in main.py).
    Configures the root logger with a console + rotating-file handler.
    """

    # Ensure log directory exists
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)

    formatter = _build_formatter(fmt)

    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    # Rotating file handler
    file_handler = logging.handlers.RotatingFileHandler(
        filename=log_file,
        maxBytes=max_mb * 1024 * 1024,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    # Root logger
    root = logging.getLogger()
    root.setLevel(level.upper())
    root.handlers.clear()

    root.addHandler(console_handler)
    root.addHandler(file_handler)

    # Uvicorn logs an unhandled exception through a handler of its own, with
    # the whole text. Its lines go through the root's formatter instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True

    # Reduce noise
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    # One line per request with its URL: a search URL is the user's question.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # One line per request, and the MCP gateway is checked every 15 s.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    # At DEBUG the MCP client logs whole messages, recipient and text included,
    # and the HTTP transport its headers.
    for name in ("mcp", "httpcore", "httpcore2"):
        logging.getLogger(name).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Return a named logger.  Usage: logger = get_logger(__name__)"""
    return logging.getLogger(name)

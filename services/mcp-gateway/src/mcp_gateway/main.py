"""
Entry point: ``uvicorn --factory mcp_gateway.main:app``.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

from starlette.applications import Starlette

from mcp_gateway.api.app import create_app
from mcp_gateway.config import GatewaySettings

# These log request headers, whole messages or database rows at DEBUG: tokens,
# arguments and results. They stay at WARNING whatever LOG_LEVEL says.
_NOISY_LOGGERS = (
    "mcp",
    "mcp_types",
    "httpx2",
    "httpcore2",
    "httpx",
    "httpcore",
    "asyncio",
    "sqlalchemy",
    "asyncpg",
)


class _JsonFormatter(logging.Formatter):
    """
    One JSON object per line. Exceptions are logged by type and place, not
    by text: the text can quote arguments or upstream content.
    """

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        if record.exc_info and record.exc_info[0] is not None:
            entry["error_type"] = record.exc_info[0].__name__
            frame = record.exc_info[2]
            while frame is not None and frame.tb_next is not None:
                frame = frame.tb_next
            if frame is not None:
                entry["error_at"] = f"{frame.tb_frame.f_code.co_filename}:{frame.tb_lineno}"
        return json.dumps(entry, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter())
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)
    for name in _NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def app() -> Starlette:
    # Every field comes from the environment.
    settings = GatewaySettings()  # type: ignore[call-arg]
    configure_logging(settings.LOG_LEVEL)
    return create_app(settings)

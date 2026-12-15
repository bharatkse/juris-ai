"""
INSERT ... ON CONFLICT for the session's dialect: Postgres in the app,
SQLite in unit tests. Both dialects' insert() share the on_conflict_* API.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession


def upsert_insert(session: AsyncSession, model: type[Any]) -> Any:
    """postgresql.insert(model), or sqlite.insert(model) on SQLite."""

    if session.bind.dialect.name == "sqlite":
        return sqlite.insert(model)
    return postgresql.insert(model)

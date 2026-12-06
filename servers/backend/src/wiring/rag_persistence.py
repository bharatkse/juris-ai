"""
The backend's side of rag_pipeline's persistence ports.

rag_pipeline's PgVectorStore and PostgresKeywordStore hold no SQLAlchemy
code: they get a RetrievalRepositoryFactory (rag_pipeline.ports) for
queries and a RAGIndexPersistenceProtocol for writes. The models, the
queries (adapters/persistence/sqlalchemy/repositories/rag_retrieval.py),
the write service (application/services/rag_index_persistence.py) and the
Alembic migrations all stay here, in one migration history.

Imports nothing from rag_pipeline: the ports are structural.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.rag_retrieval import RAGRetrievalRepository
from adapters.persistence.sqlalchemy.session import session_factory as default_session_factory


class RetrievalRepositories:
    """
    rag_pipeline.ports.RetrievalRepositoryFactory: each call opens one
    session from the (restricted, app-role) session factory and yields a
    RAGRetrievalRepository bound to it, closing the session afterwards --
    the per-operation session the stores opened themselves before.
    """

    def __init__(
        self,
        session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]] = (
            default_session_factory
        ),
    ) -> None:
        self._session_factory = session_factory

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[RAGRetrievalRepository]:
        async with self._session_factory() as session:
            yield RAGRetrievalRepository(session=session)

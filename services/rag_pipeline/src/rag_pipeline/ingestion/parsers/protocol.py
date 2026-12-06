from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol, TypeVar

from rag_pipeline.ingestion.models import ParsedBlock

SourceT_contra = TypeVar("SourceT_contra", contravariant=True)


class ParserProtocol(Protocol[SourceT_contra]):
    """
    Contract for incrementally converting a source into parsed blocks.

    Parsers must expose content lazily and must not construct a
    complete extracted-document representation.
    """

    def parse(
        self,
        *,
        source: SourceT_contra,
    ) -> Iterator[ParsedBlock]:
        """
        Incrementally extract logical content blocks from a source.
        """
        ...

"""Turns what a call carries into encrypted content and searchable hashes."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from email.utils import getaddresses
from typing import Any

from juris_crypto import (
    KeyedHash,
    KeyRing,
    Sealed,
    WrappedKey,
    keyed_hash,
    keyed_hashes,
    seal,
    unseal,
)

from mcp_gateway.audit.records import Event, IndexEntry, Record


def seal_event(
    event: Event,
    content: Mapping[str, Any] | None,
    *,
    content_keys: KeyRing,
    index_keys: KeyRing,
    recipients: Mapping[str, Any] | None = None,
) -> Record:
    """``recipients``: the arguments to index, by name."""

    if content is None:
        return Record(event=event)
    return Record(
        event=event,
        content=seal(
            json.dumps(content, ensure_ascii=False).encode(),
            record_id=event.id,
            context=event.context(),
            kek=content_keys,
        ),
        index=index_entries(recipients or {}, index_keys=index_keys),
    )


def index_entries(recipients: Mapping[str, Any], *, index_keys: KeyRing) -> tuple[IndexEntry, ...]:
    return tuple(
        IndexEntry(field, keyed_hash(index_keys, use="recipient", value=value))
        for field, argument in recipients.items()
        for value in sorted(_recipients(argument))
    )


def recipient_hashes(recipient: str, *, index_keys: KeyRing) -> list[KeyedHash]:
    """What to search for: every form of it, under every loaded key."""

    return [
        found
        for value in sorted(_recipients(recipient))
        for found in keyed_hashes(index_keys, use="recipient", value=value)
    ]


def _recipients(argument: Any) -> set[str]:
    """
    "Ann <a@example.com>, b@example.com", a list of those, or a channel, each
    without its name, spaces and capitals, so that one recipient has one hash
    however it was written.
    """

    if isinstance(argument, str):
        texts: Iterable[str] = [argument]
    elif isinstance(argument, list):
        texts = [item for item in argument if isinstance(item, str)]
    else:
        return set()

    found: set[str] = set()
    for text in texts:
        addresses = [address for _, address in getaddresses([text]) if "@" in address]
        found.update(address.strip().casefold() for address in addresses)
        if not addresses and text.strip():
            found.add(text.strip().casefold())
    return found


def open_content(row: Mapping[Any, Any], content_keys: KeyRing) -> dict[str, Any]:
    """
    A stored record's content, from its row joined with its key's. Raises
    CryptoError if the record was changed or its key isn't loaded.
    """

    sealed = Sealed(
        ciphertext=row["ciphertext"],
        version=row["content_version"],
        key=WrappedKey(row["key_id"], row["wrapped_key"]),
    )
    context = Event.from_row(row).context()
    content: dict[str, Any] = json.loads(
        unseal(sealed, record_id=row["id"], context=context, kek=content_keys)
    )
    return content

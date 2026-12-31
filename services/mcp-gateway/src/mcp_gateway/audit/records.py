"""
One audit record, before and after encryption.

``Event`` is what stays readable: never an argument, a result, a recipient or
a name the caller typed. Those are the record's content, which is encrypted.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from juris_crypto import KeyedHash, Sealed, Value, WrappedKey


class Kind(StrEnum):
    # A call reached the pipeline. Written before anything else happens.
    RECEIVED = "received"
    # Its outcome. A received call without one was cut short.
    FINISHED = "finished"
    # A signed-in caller's request that never became a call.
    REFUSED = "refused"
    # The content of a call's records was erased.
    ERASED = "erased"
    # Someone opened a call's content, or searched by recipient. Not a call.
    READ = "read"
    SEARCH = "search"
    # Sends were switched off or on, for all, a server or a tool. Not a call.
    SWITCH = "switch"


# The outcome of a call that ran and answered. The others are errors.Outcome.
COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class Event:
    id: str
    kind: Kind
    call_id: str
    # When it happened; the store adds when it was recorded, which is later
    # for a record that waited in the outbox.
    occurred_at: datetime
    # When the call was received: both of its records are erased by this time.
    received_at: datetime
    user_id: str
    role: str | None = None
    agent: str | None = None
    token_id: str | None = None
    # Names from the registry only.
    server: str | None = None
    tool: str | None = None
    outcome: str | None = None
    reason: str | None = None
    rule: str | None = None
    latency_ms: int | None = None

    @classmethod
    def from_row(cls, row: Mapping[Any, Any]) -> Event:
        values = {item.name: row[item.name] for item in fields(cls)}
        return cls(**{**values, "kind": Kind(values["kind"])})

    def context(self) -> dict[str, Value]:
        """What the content belongs to: it doesn't open for any other values."""

        return {
            "kind": self.kind.value,
            "call_id": self.call_id,
            "occurred_at": self.occurred_at,
            "received_at": self.received_at,
            "user_id": self.user_id,
            "server": self.server,
            "tool": self.tool,
        }


@dataclass(frozen=True, slots=True)
class IndexEntry:
    """A keyed hash of one recipient."""

    field: str
    hash: KeyedHash


@dataclass(frozen=True, slots=True)
class Record:
    """An event with its encrypted content, ready to be stored."""

    event: Event
    content: Sealed | None = None
    index: tuple[IndexEntry, ...] = ()
    # The content was too old to store when the record finally arrived.
    content_dropped: bool = False

    def chained_fields(self, *, recorded_at: datetime) -> dict[str, Value]:
        """
        Everything the chain protects. Not the wrapped key and the index:
        rotation changes them, and erasing removes them.
        """

        return chained_fields(
            event=self.event,
            recorded_at=recorded_at,
            content_dropped=self.content_dropped,
            content_version=self.content.version if self.content else None,
            ciphertext=self.content.ciphertext if self.content else None,
        )

    def without_content(self) -> Record:
        """Its time was up before it could be stored."""

        if self.content is None and not self.index:
            return self
        return replace(self, content=None, index=(), content_dropped=True)

    def to_json(self) -> bytes:
        event = asdict(self.event)
        for name in ("occurred_at", "received_at"):
            event[name] = event[name].isoformat()
        return json.dumps(
            {
                "event": event,
                "content": _content_json(self.content),
                "index": [
                    [entry.field, entry.hash.key_id, entry.hash.digest.hex()]
                    for entry in self.index
                ],
                "content_dropped": self.content_dropped,
            }
        ).encode()

    @classmethod
    def from_json(cls, data: bytes) -> Record:
        document = json.loads(data)
        event = document["event"]
        for name in ("occurred_at", "received_at"):
            event[name] = datetime.fromisoformat(event[name]).astimezone(UTC)
        event["kind"] = Kind(event["kind"])
        return cls(
            event=Event(**event),
            content=_content_from_json(document["content"]),
            index=tuple(
                IndexEntry(field, KeyedHash(key_id, bytes.fromhex(digest)))
                for field, key_id, digest in document["index"]
            ),
            content_dropped=document["content_dropped"],
        )


def chained_fields(
    *,
    event: Event,
    recorded_at: datetime,
    content_dropped: bool,
    content_version: int | None,
    ciphertext: bytes | None,
) -> dict[str, Value]:
    values: dict[str, Value] = {field.name: getattr(event, field.name) for field in fields(Event)}
    return {
        **values,
        "kind": event.kind.value,
        "recorded_at": recorded_at,
        "content_dropped": content_dropped,
        "content_version": content_version,
        "content_sha256": (hashlib.sha256(ciphertext).digest() if ciphertext is not None else None),
    }


def erased_id(call_id: str) -> str:
    """The ID of the record that says a call's content was erased."""

    return f"{call_id}.{Kind.ERASED}"


def read_id(call_id: str, own_id: str) -> str:
    """The ID of the record that says a call was opened: it names the call."""

    return f"{call_id}.{Kind.READ}.{own_id}"


def _content_json(content: Sealed | None) -> dict[str, Any] | None:
    if content is None:
        return None
    return {
        "ciphertext": base64.b64encode(content.ciphertext).decode(),
        "version": content.version,
        "key_id": content.key.key_id,
        "wrapped": base64.b64encode(content.key.wrapped).decode(),
    }


def _content_from_json(document: dict[str, Any] | None) -> Sealed | None:
    if document is None:
        return None
    return Sealed(
        ciphertext=base64.b64decode(document["ciphertext"]),
        version=document["version"],
        key=WrappedKey(key_id=document["key_id"], wrapped=base64.b64decode(document["wrapped"])),
    )

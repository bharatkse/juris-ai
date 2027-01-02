"""
Where records wait while the database is away: one encrypted file each, in a
directory that outlives the container.

- A file is written under a temporary name, flushed to disk, then renamed, so
  a crash leaves either the whole record or none.
- The whole file is sealed with the content key, bound to its name: it shows
  nothing but two times, and a changed or renamed file doesn't open.
- Several gateway processes may share the directory. Files are added under
  one lock, which also makes the size limit exact, and only one process at a
  time replays them. Both locks end with the process that holds them.
- Replaying is safe to repeat: the store knows a record it already has.
"""

from __future__ import annotations

import fcntl
import json
import os
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from juris_crypto import CryptoError, KeyRing, Sealed, WrappedKey, seal, unseal

from mcp_gateway.audit.records import Record

_SUFFIX = ".sealed"
_CONTEXT = {"part": "outbox"}
# Kept free for outcomes: a new call is refused before the last of the space
# is used, so that a call already made can still save what became of it.
_RESERVED = 0.1


class OutboxFullError(Exception):
    """No room, or the directory can't be written."""


class UnreadableEntryError(Exception):
    """A file that can't be opened: changed, damaged, or its key isn't loaded."""


@dataclass(frozen=True, slots=True)
class Entry:
    path: Path
    received_at: datetime
    size: int

    @property
    def record_id(self) -> str:
        return self.path.name.split("-", 2)[2].removesuffix(_SUFFIX)


class Outbox:
    """Blocking file work: call it from a thread."""

    def __init__(self, *, directory: Path, kek: KeyRing, max_bytes: int) -> None:
        self._directory = directory
        self._kek = kek
        self._max_bytes = max_bytes

    def prepare(self) -> None:
        """Raises OSError if the directory can't be used. Removes what a crash left."""

        self._directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._locked("write.lock"):
            for path in self._directory.glob("*.tmp"):
                path.unlink(missing_ok=True)

    def add(self, record: Record, *, is_outcome: bool) -> None:
        """Raises OutboxFullError. Adding a record twice keeps one."""

        name = _name(record)
        data = _seal_entry(record, name=name, kek=self._kek)
        limit = self._max_bytes if is_outcome else int(self._max_bytes * (1 - _RESERVED))
        temporary = self._directory / f"{name}.{os.getpid()}.tmp"
        try:
            with self._locked("write.lock"):
                if sum(entry.size for entry in self.entries()) + len(data) > limit:
                    raise OutboxFullError
                try:
                    self._write(temporary, data)
                    temporary.rename(self._directory / name)
                    self._sync_directory()
                finally:
                    temporary.unlink(missing_ok=True)
        except OSError:
            raise OutboxFullError from None

    def entries(self) -> list[Entry]:
        """Oldest first."""

        found = []
        for path in sorted(self._directory.glob(f"*{_SUFFIX}")):
            try:
                size = path.stat().st_size
            except FileNotFoundError:  # replayed meanwhile
                continue
            found.append(Entry(path=path, received_at=_received_at(path.name), size=size))
        return found

    def read(self, entry: Entry) -> Record:
        try:
            document = json.loads(entry.path.read_bytes())
            sealed = Sealed(
                ciphertext=bytes.fromhex(document["ciphertext"]),
                version=document["version"],
                key=WrappedKey(document["key_id"], bytes.fromhex(document["wrapped"])),
            )
            return Record.from_json(
                unseal(sealed, record_id=entry.path.name, context=_CONTEXT, kek=self._kek)
            )
        except (CryptoError, ValueError, KeyError, TypeError) as exc:
            raise UnreadableEntryError(type(exc).__name__) from None

    def drop_content(self, *, before: datetime) -> int:
        """
        Rewrite what belongs to calls received earlier than that without its
        content. Waits for a replay to end. Returns how many entries could
        not be rewritten.
        """

        failed = 0
        with self._locked("replay.lock"):
            for entry in self.entries():
                if entry.received_at >= before:
                    continue
                try:
                    record = self.read(entry)
                    stripped = record.without_content()
                    if stripped is not record:
                        self._replace(entry, stripped)
                except (UnreadableEntryError, OSError):
                    failed += 1
        return failed

    def key_ids(self) -> tuple[Counter[str], Counter[str], int]:
        """
        How many entries need each content key and each index key, and how
        many can't be read.
        """

        content: Counter[str] = Counter()
        index: Counter[str] = Counter()
        unreadable = 0
        for entry in self.entries():
            try:
                outer = json.loads(entry.path.read_bytes())["key_id"]
                record = self.read(entry)
            except FileNotFoundError:
                continue
            except (UnreadableEntryError, ValueError, KeyError, TypeError):
                unreadable += 1
                continue
            content.update({outer} | ({record.content.key.key_id} if record.content else set()))
            index.update({item.hash.key_id for item in record.index})
        return content, index, unreadable

    def _replace(self, entry: Entry, record: Record) -> None:
        data = _seal_entry(record, name=entry.path.name, kek=self._kek)
        temporary = self._directory / f"{entry.path.name}.{os.getpid()}.tmp"
        with self._locked("write.lock"):
            try:
                self._write(temporary, data)
                temporary.rename(entry.path)
                self._sync_directory()
            finally:
                temporary.unlink(missing_ok=True)

    def remove(self, entry: Entry) -> None:
        entry.path.unlink(missing_ok=True)
        self._sync_directory()

    @contextmanager
    def replaying(self) -> Iterator[bool]:
        """Whether this process may replay now; False if another one is."""

        try:
            with self._locked("replay.lock", wait=False):
                yield True
        except BlockingIOError:
            yield False

    @contextmanager
    def _locked(self, name: str, *, wait: bool = True) -> Iterator[None]:
        descriptor = os.open(self._directory / name, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            yield
        finally:
            os.close(descriptor)

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())

    def _sync_directory(self) -> None:
        descriptor = os.open(self._directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _seal_entry(record: Record, *, name: str, kek: KeyRing) -> bytes:
    sealed = seal(record.to_json(), record_id=name, context=_CONTEXT, kek=kek)
    return json.dumps(
        {
            "version": sealed.version,
            "key_id": sealed.key.key_id,
            "wrapped": sealed.key.wrapped.hex(),
            "ciphertext": sealed.ciphertext.hex(),
        }
    ).encode()


def _name(record: Record) -> str:
    """Sorts by when it happened; says when the call was received, for erasing."""

    event = record.event
    return (
        f"{_microseconds(event.occurred_at):017d}-{_microseconds(event.received_at):017d}"
        f"-{event.id}{_SUFFIX}"
    )


def _microseconds(at: datetime) -> int:
    return round(at.timestamp() * 1_000_000)


def _received_at(name: str) -> datetime:
    return datetime.fromtimestamp(int(name.split("-", 2)[1]) / 1_000_000, UTC)

"""
Re-encrypt stored provider API keys under the current master key. Nothing
runs this on a schedule: an operator runs it during a master key rotation
(docs/configuration.md "Rotating the master key"):

    make llm-credentials-rotate             # dry run: counts only
    make llm-credentials-rotate CONFIRM=1   # reseals

Every row in llm_provider_settings, global and users' own, sealed under a
version other than LLM_CREDENTIALS_KEY_VERSION is opened with its own
version's key (the PREVIOUS_* pair) and sealed again under the current one,
with the same associated data ("<owner or global>:<provider>"). The key, its
fingerprint and its updated_at are unchanged; the row's version goes up, so
an edit made from a page loaded before the rotation is refused (409) rather
than overwriting it.

- One transaction per row: the reseal, its audit row (action "rotate", no
  actor) and the change notification, so every API worker drops the row it
  cached. A row changed while this ran (version moved) is skipped and
  counted as a conflict: run again.
- A row that won't open (no key configured for its version, or tampered)
  is left as it is and counted; the run then exits 1. Nothing is printed
  about a row but counts: no key, no user id.
- Idempotent: a second run finds nothing to reseal.

Runs as the app's runtime role (session_factory), which may UPDATE
llm_provider_settings and INSERT into its audit log. Directly (from
services/backend, PYTHONPATH=src, DB_* pointing at the database):
python scripts/python/rotate_llm_credentials.py [--yes]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from adapters.persistence.sqlalchemy.repositories.llm_provider_setting import (
    LLMProviderSettingRepository,
    LLMProviderSettingsAuditLogRepository,
    credential_scope,
)
from adapters.security.credential_crypto import (
    CredentialCipherError,
    SealedCredential,
    StorageCipher,
)

ROTATE_ACTION = "rotate"


@dataclass(frozen=True, slots=True)
class _StoredRow:
    """A row as read, detached from its session. Sealed: no key in clear."""

    id: str
    owner_user_id: str | None
    provider: str
    sealed: SealedCredential
    fingerprint: str
    version: int


@dataclass(frozen=True, slots=True)
class RotationCounts:
    current: int
    """Already sealed under the current version."""
    resealed: int
    """Resealed (a dry run: would be)."""
    unreadable: int
    """Won't open: no key for its version, or tampered."""
    conflicts: int
    """Changed while the rotation ran; run again."""

    @property
    def complete(self) -> bool:
        return self.unreadable == 0 and self.conflicts == 0


async def rotate(
    session_factory: Callable[[], AsyncSession], cipher: StorageCipher, *, write: bool
) -> RotationCounts:
    """Reseal (or, a dry run, only check) every row not on the current version."""

    async with session_factory() as session:
        rows = [
            _StoredRow(
                id=row.id,
                owner_user_id=row.owner_user_id,
                provider=row.provider,
                sealed=SealedCredential(
                    ciphertext=row.encrypted_api_key,
                    nonce=row.api_key_nonce,
                    key_version=row.api_key_version,
                ),
                fingerprint=row.api_key_fingerprint,
                version=row.version,
            )
            for row in await LLMProviderSettingRepository(session=session).list_all()
        ]

    current = resealed = unreadable = conflicts = 0
    for row in rows:
        if row.sealed.key_version == cipher.current_version:
            current += 1
            continue
        scope = credential_scope(row.owner_user_id, row.provider)
        try:
            plaintext = cipher.decrypt(scope, row.sealed)
        except CredentialCipherError:
            unreadable += 1
            continue
        if not write:
            resealed += 1
            continue
        sealed = cipher.encrypt(scope, plaintext)
        del plaintext
        async with session_factory() as session:
            settings = LLMProviderSettingRepository(session=session)
            if (
                await settings.reseal(
                    setting_id=row.id, expected_version=row.version, sealed=sealed
                )
                is None
            ):
                conflicts += 1
                await session.rollback()
                continue
            await LLMProviderSettingsAuditLogRepository(session=session).add(
                owner_user_id=row.owner_user_id,
                actor_user_id=None,
                provider=row.provider,
                action=ROTATE_ACTION,
                api_key_fingerprint=row.fingerprint,
                request_id=None,
            )
            await settings.notify_changed(owner_user_id=row.owner_user_id, provider=row.provider)
            await session.commit()
        resealed += 1

    return RotationCounts(
        current=current, resealed=resealed, unreadable=unreadable, conflicts=conflicts
    )


def report(counts: RotationCounts, *, write: bool, version: int) -> str:
    lines = [
        f"Stored provider keys, master key version {version}"
        + ("" if write else " (dry run; CONFIRM=1 to reseal)")
        + ":",
        f"  already current     {counts.current:>6}",
        f"  {'resealed' if write else 'to reseal':<20}{counts.resealed:>6}",
    ]
    if counts.unreadable:
        lines.append(
            f"  won't open          {counts.unreadable:>6}  (no master key configured for "
            "their version, or tampered; left as they are)"
        )
    if counts.conflicts:
        lines.append(f"  changed meanwhile   {counts.conflicts:>6}  (run again)")
    if write and counts.complete:
        lines.append(
            "Every row is on the current version. Once every API worker has restarted, "
            "the PREVIOUS_* master key can be removed."
        )
    return "\n".join(lines)


async def main(*, write: bool) -> int:
    from adapters.persistence.sqlalchemy.session import session_factory
    from config.settings import get_settings
    from wiring.factories.llm_resolver import build_storage_cipher

    settings = get_settings()
    cipher = build_storage_cipher(settings=settings)
    if cipher is None:
        print("No master key is configured: there is nothing to rotate to.", file=sys.stderr)
        return 2
    counts = await rotate(session_factory, cipher, write=write)
    print(report(counts, write=write, version=cipher.current_version))
    return 0 if counts.complete else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--yes", action="store_true", help="reseal (default: dry run)")
    sys.exit(asyncio.run(main(write=parser.parse_args().yes)))

"""
The users' connections to one integration: starting and finishing a sign-in, reading,
ending. The connection's row is the lock: a send reads it in the transaction
that claims the approval, and ending it waits for that.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from asyncpg import PostgresError  # type: ignore[import-untyped]
from juris_crypto import CryptoError, KeyRing, keyed_hashes
from sqlalchemy import ColumnElement, Table, and_, delete, func, insert, null, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from mcp_gateway.connections.integration import SignIn, SignInRefusedError, VendorUnavailableError
from mcp_gateway.connections.tables import (
    ACTIVE,
    ENDED,
    connection_flows,
    flow_id,
    open_columns,
    open_questions,
    sealed_columns,
    vendor_connections,
    vendor_details,
)
from mcp_gateway.errors import (
    ConnectionChangedError,
    ConnectionMissingError,
    ConnectionUnavailableError,
)
from mcp_gateway.sends.tables import RELEASED, WAITING, approval_uses

logger = logging.getLogger(__name__)

FLOW_LIFETIME = timedelta(minutes=10)
DATABASE_ERRORS = (SQLAlchemyError, PostgresError, OSError, TimeoutError)
_NOT_SEALED: dict[str, Any] = {
    name: null()
    for name in ("subject", "address", "ciphertext", "content_version", "key_id", "wrapped_key")
}


class ConnectionsUnavailableError(Exception):
    """The database can't be used, or a stored token can't be opened."""


class AlreadyConnectedError(Exception):
    """One connection at a time: the user has to end it first."""


class Finished(StrEnum):
    CONNECTED = "connected"
    # Something was left unticked on the vendor's page. Nothing was stored.
    PERMISSION_MISSING = "permission_missing"
    # Unknown, used, too old, or another browser's.
    EXPIRED = "expired"
    REFUSED = "refused"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class Connection:
    id: str
    user_id: str
    state: str
    connected_at: datetime
    # None once it has ended.
    subject: str | None
    address: str | None


@dataclass(frozen=True, slots=True, repr=False)
class Started:
    url: str
    # For a cookie of the browser that started; finishing needs it.
    browser: str


class ConnectionStore:
    def __init__(
        self,
        *,
        integration: str,
        # With the operator's role; the call path only reads and ends.
        operator: AsyncEngine,
        writer: AsyncEngine,
        sign_in: SignIn,
        keys: KeyRing,
        index_keys: KeyRing,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._integration = integration
        self._operator = operator
        self._writer = writer
        self._sign_in = sign_in
        self._keys = keys
        self._index_keys = index_keys
        self._clock = clock

    def account_hashes(self, address: str) -> list[str]:
        """
        What an approval names the address by, with the active key first. The
        others are for approvals given before a key change.
        """

        hashes = {
            found.key_id: found.digest.hex()
            for found in keyed_hashes(self._index_keys, use="account", value=address.casefold())
        }
        active = hashes.pop(self._index_keys.active_id)
        return [active, *hashes.values()]

    async def of_user(self, user_id: str) -> Connection | None:
        try:
            async with self._operator.connect() as connection:
                row = (
                    await connection.execute(
                        select(vendor_connections).where(*self._mine(vendor_connections, user_id))
                    )
                ).first()
        except DATABASE_ERRORS as exc:
            raise unavailable(exc) from None
        return None if row is None else _connection(row._mapping)

    # --- Signing in ---------------------------------------------------------

    async def start(self, user_id: str) -> Started:
        state, nonce, verifier, browser = (secrets.token_urlsafe(32) for _ in range(4))
        try:
            async with self._operator.begin() as connection:
                await self._lock_user(connection, user_id)
                if await self._is_active(connection, user_id):
                    raise AlreadyConnectedError
                await connection.execute(
                    delete(connection_flows).where(
                        and_(*self._mine(connection_flows, user_id))
                        | (connection_flows.c.expires_at < self._clock())
                    )
                )
                await connection.execute(
                    insert(connection_flows).values(
                        state_hash=_hash(state),
                        user_id=user_id,
                        integration=self._integration,
                        browser_hash=_hash(browser),
                        expires_at=self._clock() + FLOW_LIFETIME,
                        **self._sealed(
                            connection_flows,
                            flow_id(self._integration, user_id),
                            json.dumps({"verifier": verifier, "nonce": nonce}),
                            user_id,
                        ),
                    )
                )
        except DATABASE_ERRORS as exc:
            raise unavailable(exc) from None
        return Started(
            url=self._sign_in.authorization_url(state=state, nonce=nonce, verifier=verifier),
            browser=browser,
        )

    async def finish(self, *, user_id: str, state: str, browser: str, code: str) -> Finished:
        try:
            async with self._operator.begin() as connection:
                row = (
                    await connection.execute(
                        delete(connection_flows)
                        .where(
                            connection_flows.c.state_hash == _hash(state),
                            *self._mine(connection_flows, user_id),
                        )
                        .returning(connection_flows)
                    )
                ).first()
        except DATABASE_ERRORS as exc:
            raise unavailable(exc) from None
        if (
            row is None
            or row.expires_at <= self._clock()
            or not secrets.compare_digest(row.browser_hash, _hash(browser))
        ):
            return Finished.EXPIRED
        try:
            secret = json.loads(
                self._opened(
                    connection_flows,
                    flow_id(self._integration, user_id),
                    row._mapping,
                    user_id,
                )
            )
            account = await self._sign_in.exchange(code=code, **secret)
        except CryptoError as exc:
            raise unavailable(exc) from None
        except VendorUnavailableError:
            return Finished.UNAVAILABLE
        except SignInRefusedError:
            return Finished.REFUSED

        if not account.permitted or account.refresh_token is None:
            await self._sign_in.revoke(account.refresh_token or account.access_token)
            return Finished.REFUSED if account.permitted else Finished.PERMISSION_MISSING
        connection_id = f"conn_{uuid.uuid4().hex}"
        try:
            async with self._operator.begin() as connection:
                await self._lock_user(connection, user_id)
                if await self._is_active(connection, user_id):
                    return Finished.EXPIRED
                # What is left of one that ended.
                await self._forget(connection, user_id)
                await connection.execute(
                    insert(vendor_connections).values(
                        id=connection_id,
                        user_id=user_id,
                        integration=self._integration,
                        state=ACTIVE,
                        subject=account.subject,
                        address=account.address,
                        connected_at=self._clock(),
                        **self._sealed(
                            vendor_connections, connection_id, account.refresh_token, user_id
                        ),
                    )
                )
        except DATABASE_ERRORS as exc:
            # Whether it was saved isn't known; revoked, it can't be used.
            await self._sign_in.revoke(account.refresh_token)
            raise unavailable(exc) from None
        self._note("integration_connected", user_id)
        return Finished.CONNECTED

    # --- Ending -------------------------------------------------------------

    async def disconnect(self, user_id: str) -> bool:
        """
        Everything of it is deleted first, then the vendor is told. False if it
        couldn't be: the user can do that on the vendor's own page.
        """

        try:
            async with self._operator.begin() as connection:
                await self._lock_user(connection, user_id)
                await connection.execute(
                    delete(connection_flows).where(*self._mine(connection_flows, user_id))
                )
                row = await self._forget(connection, user_id)
        except DATABASE_ERRORS as exc:
            raise unavailable(exc) from None
        self._note("integration_disconnected", user_id)
        if row is None or row["state"] != ACTIVE:
            return True
        try:
            token = self._opened(vendor_connections, row["id"], row, user_id)
        except CryptoError:
            return False
        return await self._sign_in.revoke(token)

    async def ended(self, connection_id: str, user_id: str) -> None:
        """The vendor no longer accepts its token. With the call path's role."""

        try:
            async with self._writer.begin() as connection:
                changed = await connection.execute(
                    update(vendor_connections)
                    .where(
                        vendor_connections.c.id == connection_id,
                        *self._mine(vendor_connections, user_id),
                        vendor_connections.c.state == ACTIVE,
                    )
                    .values(state=ENDED, **_NOT_SEALED)
                )
                if changed.rowcount:
                    await self._withdraw(connection, user_id)
        except DATABASE_ERRORS as exc:
            # The next send finds out again.
            unavailable(exc)

    # --- For a call ---------------------------------------------------------

    async def approved(self, connection_id: str, user_id: str, *, account: str) -> tuple[str, str]:
        """
        The address and refresh token of the connection the user approved with.
        ConnectionMissingError, ConnectionChangedError or
        ConnectionUnavailableError.
        """

        try:
            found = await self.token_of(connection_id, user_id)
            if found is None:
                current = await self.of_user(user_id)
                if current is not None and current.state == ACTIVE:
                    raise ConnectionChangedError
                raise ConnectionMissingError
        except ConnectionsUnavailableError:
            raise ConnectionUnavailableError from None
        connection, refresh_token = found
        assert connection.address is not None  # it is active
        if not any(
            hmac.compare_digest(known, account) for known in self.account_hashes(connection.address)
        ):
            raise ConnectionChangedError
        return connection.address, refresh_token

    async def token_of(self, connection_id: str, user_id: str) -> tuple[Connection, str] | None:
        """The active connection and its refresh token. None: it isn't there."""

        try:
            async with self._writer.connect() as connection:
                row = (
                    await connection.execute(
                        select(vendor_connections).where(
                            vendor_connections.c.id == connection_id,
                            *self._mine(vendor_connections, user_id),
                            vendor_connections.c.state == ACTIVE,
                        )
                    )
                ).first()
            if row is None:
                return None
            return _connection(row._mapping), self._opened(
                vendor_connections, connection_id, row._mapping, user_id
            )
        except (*DATABASE_ERRORS, CryptoError) as exc:
            raise unavailable(exc) from None

    async def replace_token(self, connection_id: str, user_id: str, token: str) -> None:
        """The vendor gave a new refresh token. The old one may still work."""

        try:
            async with self._writer.begin() as connection:
                await connection.execute(
                    update(vendor_connections)
                    .where(
                        vendor_connections.c.id == connection_id,
                        *self._mine(vendor_connections, user_id),
                        vendor_connections.c.state == ACTIVE,
                    )
                    .values(**self._sealed(vendor_connections, connection_id, token, user_id))
                )
        except DATABASE_ERRORS as exc:
            unavailable(exc)

    async def keep_details(
        self, connection_id: str, user_id: str, *, call_id: str, text: str
    ) -> None:
        """What the vendor answered, for support. Only while connected. Never raises."""

        record_id = uuid.uuid4().hex
        try:
            async with self._writer.begin() as connection:
                if await _holds(connection, connection_id):
                    await connection.execute(
                        insert(vendor_details).values(
                            id=record_id,
                            user_id=user_id,
                            integration=self._integration,
                            call_id=call_id,
                            created_at=datetime.now(UTC),
                            **self._sealed(vendor_details, record_id, text, user_id),
                        )
                    )
        except DATABASE_ERRORS as exc:
            logger.warning(
                "vendor_details_not_kept", extra={"fields": {"error_type": type(exc).__name__}}
            )

    # ------------------------------------------------------------------------

    def _mine(self, table: Table, user_id: str) -> tuple[ColumnElement[bool], ...]:
        """The user's rows of this integration. No statement goes without it."""

        return table.c.user_id == user_id, table.c.integration == self._integration

    def _sealed(self, table: Table, record_id: str, text: str, user_id: str) -> dict[str, Any]:
        return sealed_columns(
            table,
            record_id,
            text,
            user_id=user_id,
            integration=self._integration,
            keys=self._keys,
        )

    def _opened(self, table: Table, record_id: str, row: Mapping[Any, Any], user_id: str) -> str:
        return open_columns(
            table,
            record_id,
            row,
            user_id=user_id,
            integration=self._integration,
            keys=self._keys,
        )

    async def _forget(self, connection: AsyncConnection, user_id: str) -> dict[str, Any] | None:
        """The deleted connection's row."""

        row = (
            await connection.execute(
                delete(vendor_connections)
                .where(*self._mine(vendor_connections, user_id))
                .returning(vendor_connections)
            )
        ).first()
        await self._withdraw(connection, user_id)
        return None if row is None else dict(row._mapping)

    async def _withdraw(self, connection: AsyncConnection, user_id: str) -> None:
        """The vendor's open questions and answers. What waited for one was never sent."""

        tokens: Sequence[str] = (
            await connection.scalars(
                delete(open_questions)
                .where(*self._mine(open_questions, user_id))
                .returning(open_questions.c.token_id)
            )
        ).all()
        await release_waiting(connection, list(tokens))
        await connection.execute(delete(vendor_details).where(*self._mine(vendor_details, user_id)))

    async def _lock_user(self, connection: AsyncConnection, user_id: str) -> None:
        name = f"{self._integration}:{user_id}"
        await connection.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(name, 0))))

    async def _is_active(self, connection: AsyncConnection, user_id: str) -> bool:
        return (
            await connection.scalar(
                select(vendor_connections.c.id).where(
                    *self._mine(vendor_connections, user_id),
                    vendor_connections.c.state == ACTIVE,
                )
            )
        ) is not None

    def _note(self, event: str, user_id: str) -> None:
        logger.info(event, extra={"fields": {"user_id": user_id, "integration": self._integration}})


async def still_connected(connection: AsyncConnection, connection_id: str) -> None:
    """ConnectionMissingError, or it stays active until this transaction ends."""

    if not await _holds(connection, connection_id):
        raise ConnectionMissingError


async def _holds(connection: AsyncConnection, connection_id: str) -> bool:
    """Whether it is active, and stays so until this transaction ends."""

    found = await connection.scalar(
        select(vendor_connections.c.id)
        .where(vendor_connections.c.id == connection_id, vendor_connections.c.state == ACTIVE)
        .with_for_update(read=True)
    )
    return found is not None


async def release_waiting(connection: AsyncConnection, token_ids: list[str]) -> None:
    if token_ids:
        await connection.execute(
            update(approval_uses)
            .where(approval_uses.c.token_id.in_(token_ids), approval_uses.c.state == WAITING)
            .values(state=RELEASED, finished_at=func.now())
        )


def _connection(row: Any) -> Connection:
    return Connection(
        **{
            name: row[name]
            for name in ("id", "user_id", "state", "connected_at", "subject", "address")
        }
    )


def _hash(secret: str) -> bytes:
    # Of 32 random bytes: nothing to guess.
    return hashlib.sha256(secret.encode()).digest()


def unavailable(exc: Exception) -> ConnectionsUnavailableError:
    logger.error("connections_unavailable", extra={"fields": {"error_type": type(exc).__name__}})
    return ConnectionsUnavailableError()

"""
E2E: refresh-token rotation, reuse detection and logout revocation, over
real HTTP and real Postgres (``refresh_tokens``).

Covers what the unit tests cannot: the conditional UPDATE under two
concurrent refreshes, the commit of a family revocation on a failing
request, and the real access/refresh type checks in the app.

"After the grace window" is simulated by moving the stored ``used_at``
back in time for the test's own token row (an UPDATE on a row this test
created, on the ``_test`` database), not by sleeping.

Requires the real Postgres/Redis services with migrations applied.
Run via `make test-e2e`.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import jwt
from httpx import AsyncClient, Response
from sqlalchemy import select, update

from adapters.persistence.sqlalchemy.models.refresh_token import RefreshToken
from adapters.persistence.sqlalchemy.session import session_factory
from config.settings import get_settings
from core.constants import REFRESH_TOKEN_REUSE_GRACE_SECONDS

REFRESH = "/api/v1/auth/access-token"


def _claims(token: str) -> dict:
    return jwt.decode(token, options={"verify_signature": False})


async def _refresh(client: AsyncClient, refresh_token: str) -> Response:
    return await client.post(REFRESH, json={"refresh_token": refresh_token})


def _pair(response: Response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _family(family_id: str) -> list[RefreshToken]:
    async with session_factory() as session:
        rows = await session.execute(
            select(RefreshToken).where(RefreshToken.family_id == family_id),
        )
        return list(rows.scalars().all())


async def _age_rotation(jti: str, seconds: int) -> None:
    """Move this test's own token's rotation time into the past."""

    async with session_factory() as session:
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.id == jti)
            .values(used_at=RefreshToken.used_at - timedelta(seconds=seconds)),
        )
        await session.commit()


async def test_login_returns_an_access_and_a_refresh_token(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    refresh = _claims(registered_user["refresh_token"])

    assert refresh["type"] == "refresh"
    assert refresh["sub"] == registered_user["user_id"]

    family = await _family(refresh["fam"])
    assert [row.id for row in family] == [refresh["jti"]]
    assert family[0].used_at is None and family[0].revoked_at is None


async def test_refresh_rotates_the_pair(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    first = registered_user["refresh_token"]

    pair = _pair(await _refresh(e2e_client, first))

    assert pair["refresh_token"] != first
    assert pair["refresh_expires_in"] > 0
    assert _claims(pair["refresh_token"])["fam"] == _claims(first)["fam"]

    me = await e2e_client.get(
        f"/api/v1/users/{registered_user['user_id']}",
        headers={"Authorization": f"Bearer {pair['access_token']}"},
    )
    assert me.status_code == 200

    rows = {row.id: row for row in await _family(_claims(first)["fam"])}
    old = rows[_claims(first)["jti"]]
    assert old.used_at is not None
    assert old.replaced_by == _claims(pair["refresh_token"])["jti"]


async def test_old_token_within_grace_returns_the_same_successor(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    first = registered_user["refresh_token"]

    rotated = _pair(await _refresh(e2e_client, first))
    again = _pair(await _refresh(e2e_client, first))

    assert again["refresh_token"] == rotated["refresh_token"]
    family = await _family(_claims(first)["fam"])
    assert len(family) == 2
    assert all(row.revoked_at is None for row in family)


async def test_concurrent_refreshes_with_one_token_both_succeed_with_one_successor(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    first = registered_user["refresh_token"]

    responses = await asyncio.gather(
        *(_refresh(e2e_client, first) for _ in range(3)),
    )

    pairs = [_pair(response) for response in responses]
    assert len({pair["refresh_token"] for pair in pairs}) == 1
    family = await _family(_claims(first)["fam"])
    assert len(family) == 2
    assert all(row.revoked_at is None for row in family)


async def test_reuse_after_grace_revokes_the_family(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    first = registered_user["refresh_token"]
    rotated = _pair(await _refresh(e2e_client, first))
    await _age_rotation(_claims(first)["jti"], REFRESH_TOKEN_REUSE_GRACE_SECONDS + 1)

    reused = await _refresh(e2e_client, first)

    assert reused.status_code == 401
    family = await _family(_claims(first)["fam"])
    assert len(family) == 2
    assert all(row.revoked_at is not None for row in family)
    # The current holder is cut off too.
    assert (await _refresh(e2e_client, rotated["refresh_token"])).status_code == 401


async def test_reuse_does_not_touch_the_users_other_logins(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    other_login = await e2e_client.post(
        "/api/v1/auth/login",
        data={
            "username": registered_user["email"],
            "password": registered_user["password"],
        },
    )
    assert other_login.status_code == 200
    other_refresh = other_login.json()["refresh_token"]

    first = registered_user["refresh_token"]
    _pair(await _refresh(e2e_client, first))
    await _age_rotation(_claims(first)["jti"], REFRESH_TOKEN_REUSE_GRACE_SECONDS + 1)
    assert (await _refresh(e2e_client, first)).status_code == 401

    assert (await _refresh(e2e_client, other_refresh)).status_code == 200


async def test_logout_revokes_the_refresh_token(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    token = registered_user["refresh_token"]

    response = await e2e_client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": token},
        headers=registered_user["headers"],
    )

    assert response.status_code == 200
    (row,) = await _family(_claims(token)["fam"])
    assert row.revoked_at is not None
    assert (await _refresh(e2e_client, token)).status_code == 401


async def test_logout_without_a_body_still_succeeds(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    response = await e2e_client.post(
        "/api/v1/auth/logout",
        headers=registered_user["headers"],
    )

    assert response.status_code == 200
    (row,) = await _family(_claims(registered_user["refresh_token"])["fam"])
    assert row.revoked_at is None


async def test_logout_cannot_revoke_another_users_token(
    e2e_client: AsyncClient,
    registered_user: dict,
    second_registered_user: dict,
) -> None:
    victim = second_registered_user["refresh_token"]

    response = await e2e_client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": victim},
        headers=registered_user["headers"],
    )

    assert response.status_code == 200
    assert (await _refresh(e2e_client, victim)).status_code == 200


async def test_an_expired_refresh_token_is_rejected(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    claims = _claims(registered_user["refresh_token"])
    security = get_settings().security
    now = datetime.now(UTC)
    expired = jwt.encode(
        {**claims, "iat": now - timedelta(days=8), "exp": now - timedelta(seconds=1)},
        security.jwt_secret_key,
        algorithm=security.JWT_ALGORITHM,
    )

    assert (await _refresh(e2e_client, expired)).status_code == 401
    (row,) = await _family(claims["fam"])
    assert row.used_at is None and row.revoked_at is None


async def test_an_access_token_is_not_a_refresh_token(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    access_token = registered_user["headers"]["Authorization"].removeprefix("Bearer ")

    assert (await _refresh(e2e_client, access_token)).status_code == 401


async def test_a_refresh_token_is_not_an_access_token(
    e2e_client: AsyncClient,
    registered_user: dict,
) -> None:
    response = await e2e_client.get(
        f"/api/v1/users/{registered_user['user_id']}",
        headers={"Authorization": f"Bearer {registered_user['refresh_token']}"},
    )

    assert response.status_code == 401

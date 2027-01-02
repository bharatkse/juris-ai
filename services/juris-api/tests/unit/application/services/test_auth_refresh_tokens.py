"""
Unit tests for refresh-token issue, rotation, reuse detection and logout
revocation in AuthenticationService.

Runs against an in-memory repository with the repository's semantics
(conditional rotate, family revoke) and real JWT signing, so every token a
test presents is one the service actually issued. The real conditional
UPDATE and the race between two requests are covered by
tests/e2e/test_refresh_tokens.py.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest

from adapters.persistence.sqlalchemy.models.refresh_token import RefreshToken
from application.services.auth import AuthenticationService
from core.constants import REFRESH_TOKEN_REUSE_GRACE_SECONDS
from tests.unit.factories.user import UserFactory

SECRET = "unit-test-secret-of-at-least-32-bytes"
TTL = 7 * 24 * 60 * 60


class FakeRefreshTokenRepository:
    """In-memory stand-in with RefreshTokenRepository's semantics."""

    def __init__(self) -> None:
        self.rows: dict[str, RefreshToken] = {}

    async def create(self, token: RefreshToken) -> RefreshToken:
        self.rows[token.id] = token
        return token

    async def get(self, jti: str) -> RefreshToken | None:
        return self.rows.get(jti)

    async def mark_rotated(
        self, *, jti: str, user_id: str, successor_jti: str, now: datetime
    ) -> RefreshToken | None:
        row = self.rows.get(jti)
        if (
            row is None
            or row.user_id != user_id
            or row.used_at is not None
            or row.revoked_at is not None
            or row.expires_at <= now
        ):
            return None
        row.used_at = now
        row.replaced_by = successor_jti
        return row

    async def revoke(self, *, jti: str, user_id: str, now: datetime) -> bool:
        row = self.rows.get(jti)
        if row is None or row.user_id != user_id or row.revoked_at is not None:
            return False
        row.revoked_at = now
        return True

    async def revoke_family(self, *, family_id: str, now: datetime) -> int:
        count = 0
        for row in self.rows.values():
            if row.family_id == family_id and row.revoked_at is None:
                row.revoked_at = now
                count += 1
        return count

    async def delete_expired_for_user(self, *, user_id: str, now: datetime) -> int:
        expired = [
            jti
            for jti, row in self.rows.items()
            if row.user_id == user_id and row.expires_at <= now
        ]
        for jti in expired:
            del self.rows[jti]
        return len(expired)

    def family(self, family_id: str) -> list[RefreshToken]:
        return [row for row in self.rows.values() if row.family_id == family_id]


@dataclass
class Clock:
    now: datetime = field(default_factory=lambda: datetime.now(UTC).replace(microsecond=0))

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture(autouse=True)
def _jwt_settings() -> Iterator[None]:
    settings = MagicMock()
    settings.security.access_token_expire_minutes = 60
    settings.security.jwt_secret_key = SECRET
    settings.security.JWT_ALGORITHM = "HS256"
    settings.security.REFRESH_TOKEN_TTL = TTL
    with (
        patch("adapters.security.jwt.get_settings", return_value=settings),
        patch("application.services.auth.get_settings", return_value=settings),
    ):
        yield


@pytest.fixture
def repo() -> FakeRefreshTokenRepository:
    return FakeRefreshTokenRepository()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def user():
    return UserFactory.build(is_active=True)


@pytest.fixture
def session() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def service(
    repo: FakeRefreshTokenRepository,
    clock: Clock,
    user,
    session: AsyncMock,
) -> AuthenticationService:
    user_repository = MagicMock()
    user_repository.get = AsyncMock(return_value=user)
    return AuthenticationService(
        session=session,
        user_repository=user_repository,
        password_service=MagicMock(),
        refresh_token_repository=repo,  # type: ignore[arg-type]
        clock=clock,
    )


def _claims(token: str) -> dict:
    # Some tests issue tokens at a later time than now.
    return jwt.decode(token, SECRET, algorithms=["HS256"], options={"verify_iat": False})


@pytest.mark.asyncio
async def test_issue_tokens_returns_an_access_and_a_stored_refresh_token(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    user,
    session: AsyncMock,
) -> None:
    pair = await service.issue_tokens(user=user)

    access = _claims(pair.access_token)
    refresh = _claims(pair.refresh_token)

    assert access["type"] == "access"
    assert access["jti"]
    assert refresh["type"] == "refresh"
    assert refresh["sub"] == str(user.id)
    assert refresh["jti"] in repo.rows
    assert repo.rows[refresh["jti"]].family_id == refresh["fam"]
    assert pair.expires_in == 3600
    assert pair.refresh_expires_in == TTL
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_each_login_starts_its_own_family(
    service: AuthenticationService,
    user,
) -> None:
    first = await service.issue_tokens(user=user)
    second = await service.issue_tokens(user=user)

    assert _claims(first.refresh_token)["fam"] != _claims(second.refresh_token)["fam"]


@pytest.mark.asyncio
async def test_refresh_rotates_to_a_new_pair_in_the_same_family(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    clock: Clock,
    user,
) -> None:
    login = await service.issue_tokens(user=user)
    clock.advance(60)

    rotated = await service.rotate_refresh_token(refresh_token=login.refresh_token)

    old = _claims(login.refresh_token)
    new = _claims(rotated.refresh_token)
    assert new["jti"] != old["jti"]
    assert new["fam"] == old["fam"]
    assert repo.rows[old["jti"]].used_at == clock.now
    assert repo.rows[old["jti"]].replaced_by == new["jti"]
    assert repo.rows[new["jti"]].used_at is None
    assert _claims(rotated.access_token)["type"] == "access"


@pytest.mark.asyncio
async def test_old_token_within_grace_returns_the_same_successor_without_revoking(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    clock: Clock,
    user,
) -> None:
    login = await service.issue_tokens(user=user)
    first = await service.rotate_refresh_token(refresh_token=login.refresh_token)
    clock.advance(REFRESH_TOKEN_REUSE_GRACE_SECONDS)

    second = await service.rotate_refresh_token(refresh_token=login.refresh_token)

    assert second.refresh_token == first.refresh_token
    family = repo.family(_claims(login.refresh_token)["fam"])
    assert len(family) == 2
    assert all(row.revoked_at is None for row in family)
    # The successor still rotates normally afterwards.
    third = await service.rotate_refresh_token(refresh_token=second.refresh_token)
    assert _claims(third.refresh_token)["jti"] != _claims(second.refresh_token)["jti"]


@pytest.mark.asyncio
async def test_old_token_after_grace_is_reuse_and_revokes_the_family(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    clock: Clock,
    user,
) -> None:
    login = await service.issue_tokens(user=user)
    rotated = await service.rotate_refresh_token(refresh_token=login.refresh_token)
    clock.advance(REFRESH_TOKEN_REUSE_GRACE_SECONDS + 1)

    with pytest.raises(ValueError, match="reuse"):
        await service.rotate_refresh_token(refresh_token=login.refresh_token)

    family = repo.family(_claims(login.refresh_token)["fam"])
    assert family and all(row.revoked_at is not None for row in family)
    # The legitimate holder's current token is dead too.
    with pytest.raises(ValueError):
        await service.rotate_refresh_token(refresh_token=rotated.refresh_token)


@pytest.mark.asyncio
async def test_reuse_revokes_only_that_family(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    clock: Clock,
    user,
) -> None:
    other_login = await service.issue_tokens(user=user)
    login = await service.issue_tokens(user=user)
    await service.rotate_refresh_token(refresh_token=login.refresh_token)
    clock.advance(REFRESH_TOKEN_REUSE_GRACE_SECONDS + 1)

    with pytest.raises(ValueError):
        await service.rotate_refresh_token(refresh_token=login.refresh_token)

    other = await service.rotate_refresh_token(refresh_token=other_login.refresh_token)
    assert other.refresh_token


@pytest.mark.asyncio
async def test_successor_revoked_within_grace_fails_without_revoking_more(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    clock: Clock,
    user,
) -> None:
    login = await service.issue_tokens(user=user)
    rotated = await service.rotate_refresh_token(refresh_token=login.refresh_token)
    await service.revoke_refresh_token(
        refresh_token=rotated.refresh_token,
        user_id=str(user.id),
    )
    clock.advance(1)

    with pytest.raises(ValueError, match="Invalid refresh token"):
        await service.rotate_refresh_token(refresh_token=login.refresh_token)

    assert repo.rows[_claims(login.refresh_token)["jti"]].revoked_at is None


@pytest.mark.asyncio
async def test_logout_revokes_the_refresh_token(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    user,
) -> None:
    login = await service.issue_tokens(user=user)

    assert await service.revoke_refresh_token(
        refresh_token=login.refresh_token,
        user_id=str(user.id),
    )

    with pytest.raises(ValueError):
        await service.rotate_refresh_token(refresh_token=login.refresh_token)
    jti = _claims(login.refresh_token)["jti"]
    assert repo.rows[jti].revoked_at is not None


@pytest.mark.asyncio
async def test_logout_ignores_another_users_or_an_invalid_token(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    user,
) -> None:
    login = await service.issue_tokens(user=user)

    assert not await service.revoke_refresh_token(
        refresh_token=login.refresh_token,
        user_id="user_someone_else",
    )
    assert not await service.revoke_refresh_token(
        refresh_token="not-a-jwt",
        user_id=str(user.id),
    )
    assert all(row.revoked_at is None for row in repo.rows.values())


@pytest.mark.asyncio
async def test_an_access_token_is_rejected_as_a_refresh_token(
    service: AuthenticationService,
    user,
) -> None:
    login = await service.issue_tokens(user=user)

    with pytest.raises(ValueError, match="Invalid token type"):
        await service.rotate_refresh_token(refresh_token=login.access_token)


@pytest.mark.asyncio
async def test_an_expired_refresh_token_is_rejected(
    service: AuthenticationService,
    user,
) -> None:
    expired = jwt.encode(
        {
            "sub": str(user.id),
            "type": "refresh",
            "jti": "rtok_expired",
            "fam": "fam",
            "iat": datetime.now(UTC) - timedelta(days=8),
            "exp": datetime.now(UTC) - timedelta(seconds=1),
        },
        SECRET,
        algorithm="HS256",
    )

    with pytest.raises(ValueError, match="Invalid refresh token"):
        await service.rotate_refresh_token(refresh_token=expired)


@pytest.mark.asyncio
async def test_a_signed_token_with_no_stored_row_is_rejected_without_revoking(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    user,
) -> None:
    login = await service.issue_tokens(user=user)
    unknown = jwt.encode(
        {
            "sub": str(user.id),
            "type": "refresh",
            "jti": "rtok_unknown",
            "fam": _claims(login.refresh_token)["fam"],
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(hours=1),
        },
        SECRET,
        algorithm="HS256",
    )

    with pytest.raises(ValueError, match="Invalid refresh token"):
        await service.rotate_refresh_token(refresh_token=unknown)
    assert all(row.revoked_at is None for row in repo.rows.values())


@pytest.mark.asyncio
async def test_refresh_is_denied_for_an_inactive_user(
    service: AuthenticationService,
    user,
) -> None:
    login = await service.issue_tokens(user=user)
    user.is_active = False

    with pytest.raises(ValueError, match="User is not available"):
        await service.rotate_refresh_token(refresh_token=login.refresh_token)


@pytest.mark.asyncio
async def test_refresh_deletes_the_users_expired_rows(
    service: AuthenticationService,
    repo: FakeRefreshTokenRepository,
    clock: Clock,
    user,
) -> None:
    stale = await service.issue_tokens(user=user)
    clock.advance(TTL + 1)
    # A fresh login after the old one lapsed (its JWT is still signed with
    # the real clock, so only the row is "expired" here).
    fresh = await service.issue_tokens(user=user)

    await service.rotate_refresh_token(refresh_token=fresh.refresh_token)

    assert _claims(stale.refresh_token)["jti"] not in repo.rows

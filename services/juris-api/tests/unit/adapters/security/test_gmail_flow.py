"""The proof of who started connecting Gmail."""

from __future__ import annotations

from types import SimpleNamespace

import jwt
import pytest

from adapters.security import gmail_flow
from adapters.security.gmail_flow import issue_flow, read_flow
from adapters.security.jwt import create_access_token
from config.settings import get_settings


def test_it_names_the_user_and_the_browser() -> None:
    assert read_flow(issue_flow(user_id="user_1", browser="secret")) == ("user_1", "secret")


def test_it_ends_after_ten_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    assert gmail_flow.TTL_S == 600
    monkeypatch.setattr(gmail_flow, "TTL_S", -1)
    assert read_flow(issue_flow(user_id="user_1", browser="secret")) is None


def test_it_is_no_access_token_and_an_access_token_is_no_flow() -> None:
    flow = issue_flow(user_id="user_1", browser="secret")
    security = get_settings().security
    with pytest.raises(jwt.InvalidAudienceError):
        jwt.decode(flow, security.jwt_secret_key, algorithms=[security.JWT_ALGORITHM])
    assert (
        read_flow(
            create_access_token(
                SimpleNamespace(id="user_1", email="a@example.org", role="member", is_active=True)
            )[0]
        )
        is None
    )
    assert read_flow("") is None

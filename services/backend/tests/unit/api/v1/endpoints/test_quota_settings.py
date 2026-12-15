"""
PUT /admin/settings/quota rows <-> the stored quota.limits and
quota.user_overrides values, and the GET rows: a window overridden to
unlimited stays distinct from one not overridden, although the response
drops nulls.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from api.schemas.token_usage import UpdateQuotaSettingsRequest
from api.v1.endpoints.system_settings import _quota_response
from application.services.system_settings import SettingView


def _request(**overrides: Any) -> UpdateQuotaSettingsRequest:
    body: dict[str, Any] = {
        "limits": [
            {"role": "member", "daily_tokens": 100, "weekly_tokens": 500},
            {"role": "admin", "daily_tokens": None, "weekly_tokens": None},
        ],
        "limits_version": 1,
        "user_overrides": [
            {"user_id": "u1", "quota_window": "daily", "limit": 10},
            {"user_id": "u1", "quota_window": "weekly", "limit": None},
            {"user_id": "u2", "quota_window": "weekly", "limit": 7},
        ],
        "user_overrides_version": 1,
    }
    body.update(overrides)
    return UpdateQuotaSettingsRequest.model_validate(body)


def test_rows_become_the_stored_values() -> None:
    request = _request()

    assert request.limit_values() == {
        "member": {"daily_tokens": 100, "weekly_tokens": 500},
        "admin": {"daily_tokens": None, "weekly_tokens": None},
    }
    assert request.override_values() == {
        "u1": {"daily_tokens": 10, "weekly_tokens": None},
        "u2": {"weekly_tokens": 7},
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"limits": [{"role": "member", "daily_tokens": 1, "weekly_tokens": 1}] * 2},
        {"user_overrides": [{"user_id": "u1", "quota_window": "daily", "limit": 1}] * 2},
        {"limits": [{"role": "member", "daily_tokens": 1}]},
        {"user_overrides": [{"user_id": "u1", "quota_window": "monthly", "limit": 1}]},
    ],
    ids=["duplicate-role", "duplicate-override", "missing-window", "unknown-window"],
)
def test_malformed_rows_are_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _request(**overrides)


def _view(key: str, value: Any, version: int) -> SettingView:
    return SettingView(
        key=key,
        value=value,
        default_value=value,
        value_type="quota",
        description="",
        source="db",
        requires_restart=False,
        locked=False,
        version=version,
        is_secret=False,
        choices=(),
        minimum=None,
        maximum=None,
        updated_by=None,
        updated_at=None,
    )


def test_the_stored_values_round_trip_through_the_response_rows() -> None:
    request = _request()

    response = _quota_response(
        _view("quota.limits", request.limit_values(), 4),
        _view("quota.user_overrides", request.override_values(), 9),
    )

    assert (response.limits_version, response.user_overrides_version) == (4, 9)
    assert [row.model_dump() for row in response.user_overrides] == [
        {"user_id": "u1", "quota_window": "daily", "limit": 10},
        {"user_id": "u1", "quota_window": "weekly", "limit": None},
        {"user_id": "u2", "quota_window": "weekly", "limit": 7},
    ]
    # The rows a client reads back are the rows it may PUT again.
    again = _request(
        limits=[row.model_dump() for row in response.limits],
        user_overrides=[row.model_dump() for row in response.user_overrides],
    )
    assert again.override_values() == request.override_values()
    assert again.limit_values() == request.limit_values()

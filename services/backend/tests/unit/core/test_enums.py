"""
Unit tests for application enums.
"""

from __future__ import annotations

from core.enums import (
    CacheBackendEnum,
    EnvironmentEnum,
    GenderEnum,
    MessageRoleEnum,
    SortOrderEnum,
)


def test_environment_values() -> None:
    """
    It should expose the supported environments.
    """

    assert EnvironmentEnum.DEVELOPMENT == "development"
    assert EnvironmentEnum.STAGING == "staging"
    assert EnvironmentEnum.PRODUCTION == "production"
    assert EnvironmentEnum.TESTING == "testing"


def test_cache_backend_values() -> None:
    """
    It should expose the supported cache backends.
    """

    assert CacheBackendEnum.MEMORY == "memory"
    assert CacheBackendEnum.REDIS == "redis"


def test_gender_values() -> None:
    """
    It should expose the supported genders.
    """

    assert GenderEnum.MALE == "male"
    assert GenderEnum.FEMALE == "female"
    assert GenderEnum.OTHER == "other"


def test_message_role_values() -> None:
    """
    It should expose the supported message roles.
    """

    assert MessageRoleEnum.USER == "user"
    assert MessageRoleEnum.ASSISTANT == "assistant"
    assert MessageRoleEnum.SYSTEM == "system"
    assert MessageRoleEnum.TOOL == "tool"


def test_sort_order_values() -> None:
    """
    It should expose the supported sort orders.
    """

    assert SortOrderEnum.ASC == "asc"
    assert SortOrderEnum.DESC == "desc"


def test_enums_are_strings() -> None:
    """
    It should serialize enum members as strings.
    """

    assert isinstance(
        MessageRoleEnum.USER,
        str,
    )

    assert isinstance(
        EnvironmentEnum.DEVELOPMENT,
        str,
    )

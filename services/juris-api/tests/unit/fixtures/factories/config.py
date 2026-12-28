"""
Factory fixtures.
"""

from __future__ import annotations

import pytest

from tests.unit.factories.conversation import ConversationFactory
from tests.unit.factories.library import LibraryFactory
from tests.unit.factories.message import MessageFactory
from tests.unit.factories.user import UserFactory


@pytest.fixture(autouse=True)
def configure_factories(
    db_session,
):
    """
    Configure all factories with the active database session.
    """

    factories = (
        UserFactory,
        ConversationFactory,
        MessageFactory,
        LibraryFactory,
    )

    for factory_class in factories:
        factory_class._meta.sqlalchemy_session = db_session

    yield

    for factory_class in factories:
        factory_class._meta.sqlalchemy_session = None

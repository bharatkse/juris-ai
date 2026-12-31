"""Which messages count as going to the same person."""

from __future__ import annotations

from typing import Any

import pytest

from agentic.tools.constants import GATED_TOOLS
from agentic.tools.messaging.recipients import _TARGETS, describe_message, recipients_of


@pytest.mark.parametrize(
    "arguments",
    [
        {"to": "a@x.com"},
        {"to": "Bharat <A@x.com>"},
        {"to": "  A@X.COM "},
        {"to": '"Kumar, Bharat" <a@x.com>'},
        {"to": ["a@x.com"]},
        {"cc": "Bharat <A@x.com>"},
        {"bcc": ["A@x.com"]},
    ],
)
def test_one_address_however_it_is_written(arguments: dict[str, Any]) -> None:
    assert recipients_of("email_send", arguments) == {"a@x.com"}


@pytest.mark.parametrize(
    "arguments",
    [
        {"to": "a@x.com, B <b@x.com>"},
        {"to": "b@x.com; a@x.com"},
        {"to": ["B@x.com", "A@x.com"]},
        {"to": "b@x.com", "cc": "a@x.com"},
        {"to": "a@x.com", "bcc": ["b@x.com"]},
    ],
)
def test_the_order_and_the_field_do_not_matter(arguments: dict[str, Any]) -> None:
    assert recipients_of("email_send", arguments) == {"a@x.com", "b@x.com"}


def test_different_people_share_nothing() -> None:
    assert not recipients_of("email_send", {"to": "a@x.com"}) & recipients_of(
        "email_send", {"to": "aa@x.com", "subject": "a@x.com", "body": "a@x.com"}
    )
    assert recipients_of("email_send", {"to": "", "cc": None}) == frozenset()


def test_slack_channels() -> None:
    assert recipients_of("slack_post", {"channel": " #Case-1 "}) == {"case-1"}
    assert recipients_of("slack_post", {"channel": "case-1"}) == {"case-1"}


def test_how_a_message_is_named() -> None:
    assert describe_message("email_send", {"to": "a@x.com", "subject": "S {x}"}) == 'email "S {x}"'
    assert describe_message("slack_post", {"channel": "#c", "text": "T"}) == (
        "Slack message on the approval card above"
    )


def test_every_gated_tool_is_known() -> None:
    assert _TARGETS.keys() == GATED_TOOLS

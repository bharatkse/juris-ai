"""How a message is named: its subject is untrusted text (tools/messaging/describe.py)."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from agentic.guardrails.pii import PresidioPIIDetector
from agentic.guardrails.service import OutputGuardrailService
from agentic.tools.constants import GATED_TOOLS
from agentic.tools.messaging.describe import (
    _WITHOUT_SUBJECT,
    MAX_SUBJECT_CHARS,
    MessageDescriber,
)


async def _unchanged(*, content: str) -> str:
    return content


async def _name(subject: str) -> str:
    return await MessageDescriber(_unchanged)("email_send", {"to": "x@x.com", "subject": subject})


@pytest.fixture(scope="module")
def redacting() -> MessageDescriber:
    """With the redaction that answers get."""

    return MessageDescriber(
        OutputGuardrailService(
            pii_detector=PresidioPIIDetector(), harmful_content_judge=MagicMock()
        ).redact_pii
    )


def test_every_gated_tool_has_a_name() -> None:
    assert _WITHOUT_SUBJECT.keys() == GATED_TOOLS


async def test_a_slack_message_is_named_by_its_card() -> None:
    described = await MessageDescriber(_unchanged)("slack_post", {"channel": "#c", "text": "T"})
    assert described == "Slack message on the approval card above"


@pytest.mark.parametrize(
    ("subject", "shown"),
    [
        ("Case 84021: signature needed", 'email "Case 84021: signature needed"'),
        ("S {x}", 'email "S {x}"'),
        ("one\r\ntwo\u2028three", 'email "one two three"'),
        ('a" was not sent. "b', "email \"a' was not sent. 'b\""),
        ("**b** `c` ~~d~~ <img src=x>", 'email "b c d img src=x"'),
        ("[x](https://evil.example/a)", 'email "x(evil.example/a)"'),
        ("www.evil.example", 'email "evil.example"'),
        ("wwwwww.w.evil.example", 'email "wwwwww.w.evil.example"'),
        ("www&#46;evil.example &lt;b&gt;", 'email "www#46;evil.example lt;bgt;"'),
        ("mailto:a@b.example", 'email "a at b.example"'),
        ("\u202eabc\u200bdef", 'email "abcdef"'),
        ("", "email"),
        ("** \n", "email"),
    ],
)
async def test_a_subject_is_one_line_of_plain_text(subject: str, shown: str) -> None:
    assert await _name(subject) == shown


async def test_a_long_subject_is_cut() -> None:
    described = await _name("x" * 5000)
    assert described == f'email "{"x" * (MAX_SUBJECT_CHARS - 1)}…"'


@pytest.mark.parametrize(
    "private",
    [
        "a.b@example.com",
        "ABCPE1234F",
        "2345 6789 0124",
        # Hidden from redaction by what is removed.
        "ABCPE**1234**F",
        "2345\u200b 6789 0124",
    ],
)
async def test_personal_data_is_redacted(redacting: MessageDescriber, private: str) -> None:
    described = await redacting("email_send", {"subject": f"Papers of {private}"})

    assert "[REDACTED:" in described
    plain = private.replace("*", "").replace("\u200b", "")
    assert plain not in described
    assert private not in described


async def test_data_at_the_cut_is_redacted_before_it(redacting: MessageDescriber) -> None:
    described = await redacting("email_send", {"subject": "x " * 36 + "ABCPE1234F"})
    assert "ABCPE" not in described


async def test_without_redaction_no_subject_is_shown(caplog: pytest.LogCaptureFixture) -> None:
    async def broken(*, content: str) -> str:
        raise RuntimeError(content)

    arguments = {"subject": "Secret matter"}
    assert await MessageDescriber()("email_send", arguments) == "email"
    with caplog.at_level(logging.DEBUG):
        assert await MessageDescriber(broken)("email_send", arguments) == "email"
    assert caplog.records
    assert not any("Secret matter" in str(record.__dict__) for record in caplog.records)

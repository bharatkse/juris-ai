"""
Transport timeouts for one hosted LLM HTTP call (Groq, xAI).

They bound the connection, not the work: how long to wait for a TCP/TLS
connection, for a non-streamed answer, and between two chunks of a
streamed one. They are separate from the turn's deadline (core.deadline),
which LLMClient.generate() enforces around the whole call, retries
included, and which cancels the call when the turn's time is up.

Values: LLM_HTTP_CONNECT_TIMEOUT_S, LLM_HTTP_READ_TIMEOUT_S,
LLM_HTTP_STREAM_IDLE_TIMEOUT_S (config/llm.py). A reasoning model sends
nothing until it has reasoned, so the read timeout of a non-streamed call
is its time to the first byte.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx


@dataclass(frozen=True, slots=True)
class LLMHTTPTimeouts:
    connect_s: float = 10.0
    # A non-streamed call: the whole answer comes at once, after the
    # model is done, so this is the longest wait for any byte.
    read_s: float = 90.0
    # A streamed call: the longest gap between two chunks.
    stream_idle_s: float = 30.0

    def for_call(self, *, stream: bool) -> httpx.Timeout:
        """The httpx.Timeout to send one request with."""

        return httpx.Timeout(
            connect=self.connect_s,
            read=self.stream_idle_s if stream else self.read_s,
            write=self.connect_s,
            pool=self.connect_s,
        )

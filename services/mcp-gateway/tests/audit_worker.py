"""
A gateway process as far as the audit is concerned, for tests that need two
of them or need one to die: ``audit_worker.py <mode> <name> <count>``.
Settings come from the environment.
"""

from __future__ import annotations

import asyncio
import os
import signal
import sys

from mcp_gateway.audit.build import build_audit
from mcp_gateway.audit.recorder import Call, Caller, Recorder
from mcp_gateway.config import GatewaySettings


async def record_call(recorder: Recorder, name: str) -> None:
    call = Call(caller=Caller(user_id=name), server="s", tool="lookup", write=False)
    arguments = {"to": f"{name}@example.com"}
    await recorder.received(
        call, server="s", tool="lookup", arguments=arguments, recipients=("to",)
    )
    await recorder.finished(
        call, outcome="completed", reason="ok", rule=None, latency_ms=1, result=None
    )


async def main(mode: str, name: str, count: int) -> None:
    audit = build_audit(GatewaySettings())  # type: ignore[call-arg]
    recorder = audit.recorder
    if mode == "record-together":
        # Ready; the test starts all of them at once.
        print("ready", flush=True)
        sys.stdin.readline()
        mode = "record"
    if mode == "record":
        await asyncio.gather(*(record_call(recorder, f"{name}-{n}") for n in range(count)))
    elif mode == "record-and-die":
        for n in range(count):
            await record_call(recorder, f"{name}-{n}")
        os.kill(os.getpid(), signal.SIGKILL)
    await recorder.catch_up()
    await recorder.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], int(sys.argv[3])))

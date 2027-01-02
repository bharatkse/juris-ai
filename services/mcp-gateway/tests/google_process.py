"""
The fake Google (google_fake.py) as its own process, for tests of other services:
``google_process.py <port>``. It answers under /control what a test asks for.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import uvicorn
from google_fake import Google
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route


def controlled(google: Google) -> Any:
    async def sign_in(request: Request) -> JSONResponse:
        """The user agrees on Google's page with this address."""

        return JSONResponse(google.sign_in((await request.json())["url"]))

    async def change(request: Request) -> JSONResponse:
        """Set fields of ``Google``; ``held`` keeps its answers back until it is false."""

        for name, value in (await request.json()).items():
            if name == "held":
                if google.hold is not None:
                    google.hold.set()
                google.hold = asyncio.Event() if value else None
            elif name == "forget_tokens":
                google.forget_tokens()
            else:
                assert hasattr(google, name), name
                setattr(google, name, value)
        return JSONResponse({})

    async def seen(_: Request) -> JSONResponse:
        return JSONResponse(
            {
                "emails": google.emails,
                "requests": google.requests,
                "revoked": len(google.revoked),
                "secrets": google.secrets,
            }
        )

    app = google.app()
    app.routes.extend(
        [
            Route("/control/sign-in", sign_in, methods=["POST"]),
            Route("/control", change, methods=["POST"]),
            Route("/control", seen),
        ]
    )
    return app


if __name__ == "__main__":
    uvicorn.run(controlled(Google()), host="127.0.0.1", port=int(sys.argv[1]), log_config=None)

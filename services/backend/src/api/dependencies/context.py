"""
Request Context dependencies.
"""

from typing import cast

from fastapi import Request

from core.request_context import RequestContext


def get_request_context(request: Request) -> RequestContext:
    return cast(RequestContext, request.state.context)

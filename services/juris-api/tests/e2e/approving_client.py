"""
An HTTP client for the e2e tests that approves as the web client does: it loads
the message first and sends its fingerprint with the decision. A test about the
fingerprint itself passes ``draft_fingerprint``, which is then left alone.
"""

from __future__ import annotations

import re
from typing import Any

from httpx import AsyncClient, Response

_DECISION = re.compile(r"/approvals/[^/]+$")


class ApprovingClient(AsyncClient):
    async def post(self, url: Any, **kwargs: Any) -> Response:  # type: ignore[override]
        body = kwargs.get("json")
        if (
            _DECISION.search(str(url))
            and isinstance(body, dict)
            and body.get("decision") in ("approve", "edit")
            and "draft_fingerprint" not in body
        ):
            shown = await self.get(f"{url}/draft", headers=kwargs.get("headers"))
            # Where there is no draft to show, the decision is refused for the
            # same reason, which is what such a test looks at.
            fingerprint = (
                shown.json()["data"]["fingerprint"] if shown.status_code == 200 else "0" * 64
            )
            kwargs["json"] = {**body, "draft_fingerprint": fingerprint}
        return await super().post(url, **kwargs)

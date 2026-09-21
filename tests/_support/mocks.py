"""respx routes for external HTTP dependencies (AS, portal, Qencode API)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import httpx
import respx

from .auth import as_jwks

if TYPE_CHECKING:
    from tests.unit._fakes.qencode import FakeQencode
    from tests.unit._fakes.storage import FakeStorage

_DEFAULT_SESSION_TOKEN = "fake-qencode-session-token"
_DEFAULT_PLAYER_LICENSE_KEY = "fake-player-license-key"


def register_upstream_mocks(
    router: respx.MockRouter,
    *,
    as_jwks_url: str,
    portal_derive_url: str,
    qencode_api_base: str,
    qencode_fake: FakeQencode | None = None,
    as_jwks_json: dict | None = None,
    portal_storage_derive_url: str | None = None,
    storage_fake: FakeStorage | None = None,
) -> None:
    """Stub JWKS, portal, and Qencode API (minimal JSON or a stateful fake)."""
    jwks = as_jwks_json if as_jwks_json is not None else as_jwks()
    router.get(as_jwks_url).mock(return_value=httpx.Response(200, json=jwks))

    expires_at = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    router.post(portal_derive_url).mock(
        return_value=httpx.Response(
            200,
            json={
                "session_token": _DEFAULT_SESSION_TOKEN,
                "player_license_key": _DEFAULT_PLAYER_LICENSE_KEY,
                "expires_in": 3600,
                "expires_at": expires_at,
            },
        )
    )

    if storage_fake is not None and portal_storage_derive_url:
        storage_fake.register_respx(router, portal_storage_derive_url)

    base = qencode_api_base.rstrip("/")
    if qencode_fake is not None:
        qencode_fake.register_respx(router, base)
    else:
        router.post(url=re.compile(rf"^{re.escape(base)}/.*")).mock(
            return_value=httpx.Response(
                200,
                json={"error": 0, "message": "OK", "task_token": "fake-task-token"},
            )
        )

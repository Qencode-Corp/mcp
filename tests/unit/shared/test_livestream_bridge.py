"""L2: live streaming portal bridge (``bridge.derive_livestream_access``)."""

from __future__ import annotations

import json

import httpx
import jwt
import pytest
import respx
from jwt.algorithms import ECAlgorithm

from qencode_mcp import bridge
from qencode_mcp.config import config
from qencode_mcp.errors import LivestreamError

pytestmark = pytest.mark.unit


def _public_key() -> object:
    return ECAlgorithm.from_jwk(json.dumps(bridge.public_jwk()))


@pytest.mark.asyncio
async def test_derive_livestream_access_binds_jwt_and_returns_body() -> None:
    url = config.PORTAL_LIVESTREAM_DERIVE_URL
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization", "")
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"live_projects": [{"id": "p1", "name": "Live"}]})

    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(side_effect=handler)
        body = await bridge.derive_livestream_access(
            "user_x", "proj_1", "list_live_projects"
        )

    assert body == {"live_projects": [{"id": "p1", "name": "Live"}]}
    assert json.loads(seen["body"]) == {
        "user_sub": "user_x",
        "project_id": "proj_1",
        "op": "list_live_projects",
    }
    token = seen["auth"].removeprefix("Bearer ")
    claims = jwt.decode(
        token,
        _public_key(),
        algorithms=["ES256"],
        audience=config.PORTAL_LIVESTREAM_DERIVE_URL,
        issuer=config.RESOURCE_URL,
    )
    assert claims["purpose"] == "derive_livestream_access"
    assert claims["mcp_user_sub"] == "user_x"
    assert claims["aud"] != config.PORTAL_STORAGE_DERIVE_URL
    assert 0 < claims["exp"] - claims["iat"] <= 60


@pytest.mark.asyncio
async def test_derive_livestream_access_keeps_extra_error_fields() -> None:
    url = config.PORTAL_LIVESTREAM_DERIVE_URL
    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(
            return_value=httpx.Response(
                409,
                json={
                    "error": 1,
                    "detail": "pick a live project",
                    "code": "live_project_ambiguous",
                    "live_projects": [{"id": "p1", "name": "A"}, {"id": "p2", "name": "B"}],
                },
            )
        )
        with pytest.raises(LivestreamError) as exc:
            await bridge.derive_livestream_access("user_x", "proj_1", "create_live_stream")

    assert exc.value.code == "live_project_ambiguous"
    assert exc.value.status == 409
    assert exc.value.detail == "pick a live project"
    assert exc.value.extra["live_projects"] == [
        {"id": "p1", "name": "A"},
        {"id": "p2", "name": "B"},
    ]


@pytest.mark.asyncio
async def test_derive_livestream_access_retries_live_project_busy_once() -> None:
    url = config.PORTAL_LIVESTREAM_DERIVE_URL
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                503,
                json={"error": 1, "detail": "still creating", "code": "live_project_busy"},
            )
        return httpx.Response(200, json={"live_projects": [{"id": "p1", "name": "First"}]})

    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(side_effect=handler)
        body = await bridge.derive_livestream_access("user_x", "proj_1", "list_live_projects")

    assert calls["n"] == 2
    assert body["live_projects"][0]["id"] == "p1"

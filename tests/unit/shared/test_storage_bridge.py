"""L2: Media Storage portal bridge (``bridge.derive_storage_access``)."""

from __future__ import annotations

import json

import httpx
import jwt
import pytest
import respx
from jwt.algorithms import ECAlgorithm

from qencode_mcp import bridge
from qencode_mcp.config import config

pytestmark = pytest.mark.unit


def _public_key() -> object:
    return ECAlgorithm.from_jwk(json.dumps(bridge.public_jwk()))


@pytest.mark.asyncio
async def test_derive_storage_access_returns_body_and_binds_jwt() -> None:
    """Happy path returns the portal body; the bearer is a purpose-scoped ES256 JWT."""
    url = config.PORTAL_STORAGE_DERIVE_URL
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization", "")
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"buckets": [{"name": "b1"}]})

    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(side_effect=handler)
        body = await bridge.derive_storage_access("user_x", "proj_1", "list_buckets")

    assert body == {"buckets": [{"name": "b1"}]}
    assert json.loads(seen["body"]) == {
        "user_sub": "user_x",
        "project_id": "proj_1",
        "op": "list_buckets",
    }

    token = seen["auth"].removeprefix("Bearer ")
    claims = jwt.decode(
        token,
        _public_key(),
        algorithms=["ES256"],
        audience=config.PORTAL_STORAGE_DERIVE_URL,
        issuer=config.RESOURCE_URL,
    )
    assert claims["purpose"] == "derive_storage_access"
    assert claims["mcp_user_sub"] == "user_x"
    assert 0 < claims["exp"] - claims["iat"] <= 60


@pytest.mark.asyncio
async def test_derive_storage_access_forwards_op_params() -> None:
    url = config.PORTAL_STORAGE_DERIVE_URL
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content.decode()))
        return httpx.Response(200, json={"url": "https://x", "method": "GET"})

    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(side_effect=handler)
        await bridge.derive_storage_access(
            "user_x", "proj_1", "get_object", bucket="b", key="k", expires=600
        )

    assert captured == {
        "user_sub": "user_x",
        "project_id": "proj_1",
        "op": "get_object",
        "bucket": "b",
        "key": "k",
        "expires": 600,
    }


@pytest.mark.asyncio
async def test_derive_storage_access_surfaces_status_and_code() -> None:
    """A flat portal error envelope becomes an actionable RuntimeError."""
    url = config.PORTAL_STORAGE_DERIVE_URL
    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(
            return_value=httpx.Response(
                409,
                json={"error": 1, "detail": "storage still provisioning",
                      "code": "storage_not_ready", "status": "inprogress"},
            )
        )
        with pytest.raises(RuntimeError) as exc:
            await bridge.derive_storage_access("user_x", "proj_1", "list_buckets")

    message = str(exc.value)
    assert "409" in message
    assert "storage_not_ready" in message
    assert "storage still provisioning" in message


@pytest.mark.asyncio
async def test_derive_storage_access_raises_typed_storage_error() -> None:
    """The failure is a StorageError carrying the portal ``code`` + HTTP status.

    StorageError subclasses RuntimeError, so the message/behaviour is unchanged;
    the typed attributes are what usage analytics reads to classify the row as a
    handled ``tool_error`` (``code`` → ``error_detail``) rather than ``unexpected``.
    """
    from qencode_mcp.errors import StorageError

    url = config.PORTAL_STORAGE_DERIVE_URL
    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(
            return_value=httpx.Response(
                404,
                json={"error": 1, "detail": "bucket 'nope' not found",
                      "code": "bucket_not_found", "status": "error"},
            )
        )
        with pytest.raises(StorageError) as exc:
            await bridge.derive_storage_access("user_x", "proj_1", "list_objects", bucket="nope")

    assert isinstance(exc.value, RuntimeError)  # backward-compatible type
    assert exc.value.code == "bucket_not_found"
    assert exc.value.status == 404


@pytest.mark.asyncio
async def test_derive_storage_access_handles_non_json_error_body() -> None:
    """A non-JSON portal error still yields a usable RuntimeError with the status."""
    url = config.PORTAL_STORAGE_DERIVE_URL
    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(return_value=httpx.Response(502, text="Bad Gateway (nginx)"))
        with pytest.raises(RuntimeError) as exc:
            await bridge.derive_storage_access("user_x", "proj_1", "list_buckets")

    message = str(exc.value)
    assert "502" in message
    assert "Bad Gateway" in message


@pytest.mark.asyncio
async def test_derive_storage_access_redacts_secret_in_error_body() -> None:
    """If the portal ever echoes a JWT in an error body, it must not leak."""
    from qencode_mcp.secrets_filter import REDACTION

    fake_jwt = (
        "eyJhbGciOiJFUzI1NiJ9.eyJpc3MiOiJodHRwczovL3Rlc3QvIn0"
        ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    url = config.PORTAL_STORAGE_DERIVE_URL
    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(
            return_value=httpx.Response(401, json={"error": 1, "detail": f"bad {fake_jwt}"})
        )
        with pytest.raises(RuntimeError) as exc:
            await bridge.derive_storage_access("user_x", "proj_1", "list_buckets")

    message = str(exc.value)
    assert fake_jwt not in message
    assert REDACTION in message


@pytest.mark.asyncio
async def test_derive_storage_access_read_timeout_is_readable() -> None:
    """A portal ReadTimeout on the storage derive POST is a non-empty BridgeError."""
    import re

    from qencode_mcp.errors import BridgeError

    url = config.PORTAL_STORAGE_DERIVE_URL
    with respx.mock(assert_all_called=True) as router:
        router.post(url).mock(side_effect=httpx.ReadTimeout(""))
        with pytest.raises(BridgeError) as exc:
            await bridge.derive_storage_access("user_x", "proj_1", "list_buckets")

    message = str(exc.value)
    assert message, "BridgeError message must be non-empty"
    assert "ReadTimeout" in message
    # QCD-5490: no portal URL in the client-facing text; it lives on ``detail``.
    assert url not in message
    assert url in exc.value.detail
    assert re.search(r"after \d+\.\d+s", exc.value.detail)

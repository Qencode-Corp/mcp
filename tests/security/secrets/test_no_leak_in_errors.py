"""L5 / MCP01: integration tests that real code paths do not leak secrets.

The unit tests in ``test_secret_redaction.py`` pin the regex
contract. This file pins that the redactor is **wired in** at the
two known leak surfaces:

1. **Output sanitisation** (``sanitize._walk`` → every tool return
   value). A buggy or malicious upstream that echoes a JWT in
   ``error_description`` / ``message`` must not surface that JWT to
   the LLM.
2. **Portal-bridge error path** (``bridge.derive_session_token``).
   Portal QA outages have historically echoed the entire bearer
   JWT back in 4xx bodies; the RuntimeError that bubbles up must
   not carry it.

If a NEW leak surface is identified later (e.g. an HTTP-client log,
a debug ``repr()`` somewhere), this file is where the proof-of-wiring
test belongs.

Anchored at OWASP MCP01 and THREAT_MODEL.md §1 (A1–A3) + §2 (T3).
"""

from __future__ import annotations

import httpx
import pytest

from qencode_mcp import bridge
from qencode_mcp.secrets_filter import REDACTION
from qencode_mcp.server import get_job_status
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.qencode import FakeQencode

pytestmark = [pytest.mark.security, pytest.mark.asyncio]

# Same shape as in the unit tests — three base64url segments
# starting with the standard JOSE header prefix.
_FAKE_JWT = (
    "eyJhbGciOiJFUzI1NiIsImtpZCI6ImZha2UifQ"
    ".eyJpc3MiOiJodHRwczovL3Rlc3QvIn0"
    ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)


# ---------------------------------------------------------------------------
# Output sanitiser is wired
# ---------------------------------------------------------------------------


async def _provisioned_token(fake: FakeQencode) -> str:
    body = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1]
    token = body["task_token"]
    fake.handle(
        "/v1/start_encode2",
        {
            "task_token": token,
            "query": '{"query": {"source": "https://example.com/v.mp4", "format": []}}',
        },
    )
    return token


async def test_get_job_status_redacts_jwt_in_error_description(respx_with_fake) -> None:
    """An upstream that echoes a JWT in ``error_description`` is scrubbed.

    Reproduces the worst case: portal or Qencode debug build echoes
    the bearer header value (which legitimately contains a JWT)
    back in the JSON error envelope. The tool result must still
    reach the agent — but with the JWT replaced.
    """
    _, fake = respx_with_fake
    task_token = await _provisioned_token(fake)
    fake.queue_http(
        "/v1/status",
        json_body={
            "error": 0,
            "statuses": {
                task_token: {
                    "status": "error",
                    "error": 99,
                    "error_description": f"upstream auth failed: Bearer {_FAKE_JWT}",
                    "percent": 0,
                    "videos": [],
                }
            },
        },
    )

    async with tool_auth_context():
        result = await get_job_status(task_token)

    assert _FAKE_JWT not in str(result), (
        "The fake JWT leaked through `get_job_status` to the agent — "
        "secrets_filter is NOT wired into sanitize._walk. Check that "
        "sanitize.py imports redact_known_secrets and applies it to "
        "every string in the walker."
    )
    assert REDACTION in str(result)
    # The error_description field is in WRAP_FIELDS so the redacted
    # string ends up wrapped — both signals (redaction + wrapper)
    # must coexist; neither layer disables the other.
    assert "<qencode_untrusted>" in str(result)


async def test_get_job_status_redacts_pem_in_message(respx_with_fake) -> None:
    """If a buggy log path puts a private key into ``message``, scrub it."""
    _, fake = respx_with_fake
    task_token = await _provisioned_token(fake)
    pem_block = (
        "-----BEGIN PRIVATE KEY-----\n"
        "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDFakeContent\n"
        "BlobBlobBlobBlobBlobBlobBlobBlobBlobBlobBlobBlobBlobBlobBlob\n"
        "-----END PRIVATE KEY-----"
    )
    fake.queue_http(
        "/v1/status",
        json_body={
            "error": 0,
            "statuses": {
                task_token: {
                    "status": "processing",
                    "percent": 50,
                    "error": 0,
                    "videos": [],
                    "message": f"diag dump: {pem_block}",
                }
            },
        },
    )

    async with tool_auth_context():
        result = await get_job_status(task_token)

    assert "BEGIN PRIVATE KEY" not in str(result)
    assert "FakeContent" not in str(result)
    assert REDACTION in str(result)


async def test_clean_status_response_is_unchanged_by_redactor(respx_with_fake) -> None:
    """Defensive: legitimate IDs and tokens MUST NOT be redacted.

    The fake's ``task_token`` is a UUID-shaped string. If the redactor
    is too aggressive it would mangle this and break every caller
    that expects to round-trip the token. This test pins that we
    don't.
    """
    _, fake = respx_with_fake
    task_token = await _provisioned_token(fake)

    async with tool_auth_context():
        result = await get_job_status(task_token)

    assert REDACTION not in str(result), (
        "A clean status response was modified by the redactor. The "
        "task_token UUID is being matched by a secret pattern — "
        "tighten the regex or add a negative test sample."
    )
    assert result.get("status") in {"queued", "processing", "completed"}


# ---------------------------------------------------------------------------
# Bridge error path is wired
# ---------------------------------------------------------------------------


async def test_bridge_redacts_jwt_echoed_in_portal_error_body(
    respx_with_fake,
) -> None:
    """A portal 401 body containing a JWT must not surface in the RuntimeError.

    Reconfigures the portal-derive mock to return a 401 whose body
    contains a JWT (the actual incident shape from QA portal
    outages), then exercises ``derive_session_token`` and inspects
    the resulting ``RuntimeError`` message.
    """
    router, _ = respx_with_fake
    portal_url = bridge.config.PORTAL_DERIVE_URL

    # Cache must be empty; otherwise derive_session_token short-circuits
    # the HTTP request and the mock is never invoked.
    bridge._session_cache.clear()

    # Override the default 200 mock with a 401 echoing the JWT.
    router.post(portal_url).mock(
        return_value=httpx.Response(
            401,
            text=(
                f'{{"detail":"alg value is not allowed","echo_header":'
                f'"Bearer {_FAKE_JWT}"}}'
            ),
        )
    )

    with pytest.raises(RuntimeError) as exc_info:
        await bridge.derive_session_token("test-user", "test-project")

    message = exc_info.value.detail
    assert _FAKE_JWT not in message, (
        "Portal echoed a JWT in its 401 body and it bubbled into the "
        "RuntimeError verbatim — redact_known_secrets is NOT being "
        "called on resp.text in bridge.derive_session_token. Restore "
        "the redact call (`body = redact_known_secrets(resp.text[:300])`)."
    )
    assert REDACTION in message
    # The diagnostic hint we attach (recognising the "alg value is not
    # allowed" portal bug) must still fire — scrubbing the body must
    # not interfere with the substring match that triggers it.
    assert "MCP router was dropped" in message, (
        "The portal-side-bug hint (`alg value is not allowed`) was "
        "suppressed by the redactor — the substring match must run "
        "against text where that English phrase still survives."
    )


async def test_bridge_does_not_redact_non_secret_portal_body(
    respx_with_fake,
) -> None:
    """A portal 500 body with no secret-shaped content stays readable."""
    router, _ = respx_with_fake
    portal_url = bridge.config.PORTAL_DERIVE_URL

    bridge._session_cache.clear()
    router.post(portal_url).mock(
        return_value=httpx.Response(
            500,
            text='{"detail":"unexpected upstream condition for project X"}',
        )
    )

    with pytest.raises(RuntimeError) as exc_info:
        await bridge.derive_session_token("test-user", "test-project")

    message = exc_info.value.detail
    assert "unexpected upstream condition" in message, (
        "Plain-text portal error message was redacted by the secrets "
        "filter — the regex is over-broad. Add a negative sample to "
        "tests/security/secrets/test_secret_redaction.py and tighten it."
    )
    assert REDACTION not in message


async def test_bridge_error_truncated_to_known_window(respx_with_fake) -> None:
    """The redactor must not break the existing 300-char truncation contract.

    Bridge truncates portal bodies to ``resp.text[:300]`` before
    redaction (smallest log-noise budget). The redactor running
    on a string up to 300 chars must produce a string still bounded
    by a reasonable size — pin this so future "look, just dump the
    whole body" refactors get pushed back at review.
    """
    router, _ = respx_with_fake
    portal_url = bridge.config.PORTAL_DERIVE_URL

    bridge._session_cache.clear()
    big_body = "x" * 10_000
    router.post(portal_url).mock(
        return_value=httpx.Response(500, text=big_body),
    )

    with pytest.raises(RuntimeError) as exc_info:
        await bridge.derive_session_token("test-user", "test-project")

    # Allow generous slack — header text from the surrounding error
    # contributes some extra bytes — but the dumped body must still
    # be truncated, not the full 10 000 chars.
    message = exc_info.value.detail
    assert len(message) < 1024, (
        f"derive-session-token error message length {len(message)} "
        f"exceeds the documented log-noise budget. If the truncation "
        f"window in bridge.py was widened, update both this assertion "
        f"and the comment in bridge.py."
    )


async def test_bridge_jwt_with_only_secrets_message(respx_with_fake) -> None:
    """When the entire portal body is just a secret, the error stays useful.

    Without redaction the RuntimeError would print the full JWT.
    With redaction we still get a parseable diagnostic — status
    code + placeholder — that a human can act on without exposing
    auth material.
    """
    router, _ = respx_with_fake
    portal_url = bridge.config.PORTAL_DERIVE_URL

    bridge._session_cache.clear()
    router.post(portal_url).mock(
        return_value=httpx.Response(401, text=_FAKE_JWT),
    )

    with pytest.raises(RuntimeError) as exc_info:
        await bridge.derive_session_token("test-user", "test-project")

    message = exc_info.value.detail
    assert _FAKE_JWT not in message
    assert REDACTION in message
    # Status code must still be in the message — that's the actionable bit.
    assert "401" in message


async def test_bridge_client_message_has_no_url_body_or_hint(respx_with_fake) -> None:
    """QCD-5490: ``str(BridgeError)`` is what the model sees; keep it short.

    The portal URL, the response body and the operational hint are logged
    server-side and live only on ``.detail``.
    """
    router, _ = respx_with_fake
    portal_url = bridge.config.PORTAL_DERIVE_URL

    bridge._session_cache.clear()
    router.post(portal_url).mock(
        return_value=httpx.Response(
            401, text='{"detail":"alg value is not allowed","internal":"secret-router"}'
        )
    )

    with pytest.raises(bridge.BridgeError) as exc_info:
        await bridge.derive_session_token("test-user", "test-project")

    message = str(exc_info.value)
    assert message == "derive-session-token failed: portal returned HTTP 401"
    assert "/internal/mcp/" not in message
    assert "secret-router" not in message
    assert "MCP router was dropped" not in message
    # The detail is kept for the server-side log.
    assert "secret-router" in exc_info.value.detail
    assert "MCP router was dropped" in exc_info.value.detail

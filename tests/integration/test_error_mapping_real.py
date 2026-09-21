"""L3 error mapping — real Qencode failures vs the L2 mapping table.

Phase 2 §"Test categories — Real error responses vs the error-mapping
table" requires every documented L2 error to be triggered against the
real API at least once. We cover the rows that are reachable from a
QA tenant without admin privileges or fault-injection infra:

Row in L2 table              | Reachable in L3?     | Test
-----------------------------+----------------------+--------------------------------------
HTTP 400 validation          | as in-band error     | test_http_400_equivalent_real_*
HTTP 401 (bad credential)    | via portal           | test_bridge_real::test_invalid_user_sub_*
HTTP 403 (insufficient plan) | as portal 403/404    | test_bridge_real::test_project_mismatch_*
HTTP 404 (job not found)     | yes (unknown token)  | test_http_404_unknown_task_token_real
HTTP 409 (terminal state)    | not reproducible     | covered in L2; L3 skip rationale below
HTTP 429 (rate-limited)      | not reproducible     | covered in L2; L3 skip rationale below
HTTP 500/502/503             | not reliable         | covered in L2; L3 skip rationale below
Network timeout              | not reproducible     | covered in L2
Connection refused           | not reproducible     | covered in L2
Malformed JSON               | not reproducible     | covered in L2
Empty body                   | not reproducible     | covered in L2

The handler-level validation tests (bad source URL, unknown output)
sit in the same file because they also live under "what does a
request-shape error look like through the real stack" — handler must
catch them BEFORE any portal/api-qa round-trip.

Every L3 error test asserts no secret-shaped substring from the
request leaks into the error surface (str/repr/caplog). This is a
direct L3 extension of ``tests/unit/shared/test_redaction.py``.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from qencode_mcp.errors import QencodeAPIError
from tests.integration._support.call_context import DirectCallContext
from tests.integration._support.naming import payload_tag

pytestmark = pytest.mark.l3


# ---------------------------------------------------------------------------
# Secret patterns we deliberately plant in requests to verify they NEVER
# come back to us through the error surface. Keep these in sync with
# tests/unit/shared/test_redaction.py — same intent, different layer.
# ---------------------------------------------------------------------------

_FAKE_AWS_ACCESS_KEY = "AKIAIOSFODNN7EXAMPLE"  # nosec — AWS doc-only example
_FAKE_AWS_SECRET_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"  # nosec — same
_FAKE_SK_TOKEN = "sk_test_4eC39HqLyjWDarjtT1zdp7dc"  # nosec — Stripe doc-only
_LEAK_PATTERNS = (_FAKE_AWS_ACCESS_KEY, _FAKE_AWS_SECRET_KEY, _FAKE_SK_TOKEN)


def _assert_no_secret_leak(*texts: str, label: str) -> None:
    """Fail if any planted secret pattern appears in any of the given strings."""
    blob = "\n".join(texts)
    for needle in _LEAK_PATTERNS:
        assert needle not in blob, (
            f"{label}: planted secret {needle!r} leaked into the error surface — "
            f"redaction broken. See tests/unit/shared/test_redaction.py for the "
            f"L2 equivalent."
        )


def _stringify_error(e: BaseException) -> tuple[str, str]:
    """Return (str(e), repr(e)) — both go into the leak assertion."""
    return str(e), repr(e)


def _planted_source_url() -> str:
    """A source URL that embeds every leak pattern in different positions.

    Host fragment + query string + ``Authorization``-style query param.
    Designed so a naive "echo the input" upstream behaviour would
    reflect at least one of the patterns straight back at us.
    """
    return (
        f"https://{_FAKE_AWS_ACCESS_KEY}.example.com/source.mp4"
        f"?X-Amz-Signature={_FAKE_AWS_SECRET_KEY}"
        f"&token={_FAKE_SK_TOKEN}"
    )


# ---------------------------------------------------------------------------
# Row: HTTP 404 (job not found) — real api-qa
# ---------------------------------------------------------------------------


async def test_http_404_unknown_task_token_real(
    mcp_ctx: DirectCallContext,
) -> None:
    """#15 / L2-row HTTP 404 — unknown task_token must not raise; tool surfaces api answer.

    api-qa's actual behaviour for an unknown token is to silently echo back a
    bare ``{"status_url": "..."}`` document — no error field, no status
    field. We accept any of the three shapes (error/status/status_url) as
    long as the tool returns a dict the agent can introspect rather than
    crashing on a parse error. This matches the L2 mapping-table row
    "HTTP 404 (job not found)" in spirit; the upstream wire shape happens
    to be 200 OK with an under-specified body.
    """
    result = await mcp_ctx.call_tool(
        "get_job_status", {"task_token": "l3-totally-fake-task-token-0000"}
    )
    assert isinstance(result, dict)
    assert (
        "error" in result
        or "status" in result
        or "status_url" in result
    ), f"unexpected get_job_status shape on unknown token: {result!r}"


# ---------------------------------------------------------------------------
# Row: HTTP 400 (validation) — handler-level catches (no upstream call)
# ---------------------------------------------------------------------------


async def test_handler_validation_rejects_bad_source_url(
    mcp_ctx: DirectCallContext,
) -> None:
    """#16 — bad source URL is caught by ``_validate_source`` before the bridge runs.

    Equivalent to L2 row HTTP 400 (validation), but caught EARLIER —
    before any portal or api-qa round-trip. Important to keep in L3:
    proves the handler validator is reached even with the real auth
    context, not bypassed by some auth-mediated short-circuit.
    """
    error_text = ""
    error_repr = ""
    try:
        await mcp_ctx.call_tool(
            "transcode_video",
            {
                "source": "not-a-url",
                "outputs": [
                    {"output": "mp4", "video_codec": "libx264", "resolution": 240}
                ],
                "payload": payload_tag("invalid_source"),
            },
        )
    except (ValueError, QencodeAPIError) as e:
        error_text, error_repr = _stringify_error(e)
    else:
        pytest.fail("handler validator did not reject 'not-a-url'")

    _assert_no_secret_leak(error_text, error_repr, label="bad_source_url")


async def test_handler_validation_rejects_unknown_output_value(
    mcp_ctx: DirectCallContext,
) -> None:
    """#17 — unknown ``output`` value: validator rejects before any upstream call.

    The validator quotes the offending value back to the agent so the
    error self-explains; we assert that AND that no planted secret
    pattern from elsewhere in the request leaks into the message.
    """
    with pytest.raises(ValueError) as exc:
        await mcp_ctx.call_tool(
            "transcode_video",
            {
                "source": _planted_source_url(),
                "outputs": [{"output": "magic_codec"}],
                "payload": payload_tag("unknown_output"),
            },
        )
    error_text, error_repr = _stringify_error(exc.value)
    assert "magic_codec" in error_text
    _assert_no_secret_leak(error_text, error_repr, label="unknown_output_value")


# ---------------------------------------------------------------------------
# Row: HTTP 400-equivalent — semantically bad query that bypasses our guard
# and reaches api-qa, which rejects it with an in-band error envelope.
#
# api-qa wraps most validation failures as 200 OK with ``error != 0`` in
# the JSON body; QencodeClient._post turns that into QencodeAPIError.
# Unknown ``video_codec`` is the cleanest "guaranteed in-band reject"
# trigger that our local _validate_outputs_shape lets through: we only
# enforce the ``output`` enum locally, not codec names.
# ---------------------------------------------------------------------------


@pytest.mark.l3_fails_backend
async def test_http_400_equivalent_real_via_unknown_video_codec(
    mcp_ctx: DirectCallContext,
) -> None:
    """L2-row HTTP 400 (validation) — api-qa real in-band reject of unknown codec.

    Submits a job whose ``output`` enum value is valid (so our local
    guard accepts it) but whose ``video_codec`` is nonsense. api-qa
    must reject the request; the tool must surface that as a structured
    ``QencodeAPIError`` (with non-zero code), and NOT as a raw stack
    trace or HTTP 5xx.

    Uses ``start_encode2_raw`` rather than ``transcode_video`` because
    the former lets us pass the exact wire shape api-qa sees, which is
    the point of the mapping-table verification.
    """
    source = _planted_source_url()
    bad_query: dict[str, Any] = {
        "source": source,
        "encoder_version": 2,
        "format": [
            {
                "output": "mp4",
                "video_codec": "fake_codec_does_not_exist_l3",
                "audio_codec": "libfdk_aac",
                "resolution": 240,
            }
        ],
    }

    error_text = ""
    error_repr = ""
    try:
        await mcp_ctx.call_tool(
            "start_encode2_raw",
            {"query": bad_query, "payload": payload_tag("bad_codec_400")},
        )
    except QencodeAPIError as e:
        error_text, error_repr = _stringify_error(e)
        # Real api-qa reject must carry a non-zero error code; code 0 would
        # mean we somehow turned a success into an exception, which is a
        # connector bug, not an API rejection.
        assert e.code != 0, f"expected non-zero in-band error code, got: {e!r}"
    except ValueError as e:
        # Acceptable degenerate path: if api-qa ever ships a stricter
        # validator that matches our local enum and our guard catches it
        # first. Still must not leak.
        error_text, error_repr = _stringify_error(e)
        pytest.skip(
            "local validator now also rejects 'fake_codec_does_not_exist_l3'; "
            "pick a different bypass shape — see L2 test_error_mapping for ideas."
        )
    else:
        pytest.fail(
            "api-qa accepted a job with a nonsense video_codec — either the "
            "API contract relaxed, or our test bypass shape no longer reaches "
            "the codec validator. Pick a different bad shape."
        )

    _assert_no_secret_leak(error_text, error_repr, label="bad_codec_in_band_400")


# ---------------------------------------------------------------------------
# Row: HTTP 400/409/in-band — destination needs creds but none provided.
# Real api-qa behaviour differs between submit-time and output-time
# validation; we accept both.
# ---------------------------------------------------------------------------


@pytest.mark.l3_fails_backend
async def test_missing_destination_credentials_real_in_band_error(
    mcp_ctx: DirectCallContext,
) -> None:
    """#18 / L2-row HTTP 400 — destination without creds: in-band reject or terminal error.

    The shape depends on whether Qencode validates the destination at
    submit time or at output time. We accept both: a ``QencodeAPIError``
    from the start_encode2 call (submit-time validation), OR a terminal
    status body with ``error != 0`` (deferred validation). Either way,
    no planted secret may leak.
    """
    error_text = ""
    error_repr = ""
    submitted: dict | None = None
    try:
        submitted = await mcp_ctx.call_tool(
            "transcode_video",
            {
                "source": _planted_source_url(),
                "outputs": [
                    {
                        "output": "mp4",
                        "video_codec": "libx264",
                        "resolution": 240,
                        "destination": {
                            "url": "s3://us-east-1.amazonaws.com/l3-fake-bucket/out.mp4"
                        },
                    }
                ],
                "payload": payload_tag("missing_creds"),
            },
        )
    except QencodeAPIError as e:
        error_text, error_repr = _stringify_error(e)
        assert e.code != 0, f"expected non-zero in-band error code, got: {e!r}"
        _assert_no_secret_leak(error_text, error_repr, label="missing_creds_submit")
        return

    assert submitted is not None
    final = await mcp_ctx.call_tool(
        "get_job_status", {"task_token": submitted["task_token"]}
    )
    # Deferred-validation path: terminal status must signal failure.
    # We don't wait_for_job here to save quota; the initial status is
    # often already terminal because api-qa front-loads destination
    # auth as a synchronous step.
    assert (
        final.get("error")
        or final.get("status") in {"error", "failed"}
        or "error_description" in final
    ), (
        f"job with bad destination neither failed at submit time nor showed "
        f"a terminal error in status: {final!r}"
    )
    _assert_no_secret_leak(str(final), label="missing_creds_status_body")


# ---------------------------------------------------------------------------
# L3 redaction — the smoking-gun test for "do we ever echo back secrets".
# Extends #19 with caplog assertion (Phase 2 §"Logs include only the prefix
# of any API key, never the full value") and the wider pattern set.
# ---------------------------------------------------------------------------


@pytest.mark.l3_fails_backend
async def test_error_message_does_not_leak_secret_from_request(
    mcp_ctx: DirectCallContext,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """#19 — planted secrets in request never appear in error str/repr/log.

    Covers three exfiltration channels at once:
    1. ``str(exception)`` surfaced to the agent
    2. ``repr(exception)`` (some FastMCP serializers prefer this)
    3. ``caplog.text`` — the full log capture, matching Phase 2 §
       "Logs include only the prefix of any API key".

    Failure here means redaction is broken somewhere in the chain
    (handler validator / bridge / QencodeClient / tool wrapper) — find
    the layer that echoed the secret and fix it. Do NOT relax the
    assertion: the secrets here are deliberately doc-only placeholders
    so a real leak would be just as visible.
    """
    caplog.set_level(logging.DEBUG)
    crafted_url = _planted_source_url()

    error_text = ""
    error_repr = ""
    try:
        await mcp_ctx.call_tool(
            "transcode_video",
            {
                "source": crafted_url,
                "outputs": [{"output": "mp4", "video_codec": "libx264", "resolution": 240}],
                "payload": payload_tag("redaction"),
            },
        )
    except (ValueError, QencodeAPIError) as e:
        error_text, error_repr = _stringify_error(e)
    except Exception as e:  # pragma: no cover — defensive
        error_text, error_repr = _stringify_error(e)

    _assert_no_secret_leak(
        error_text,
        error_repr,
        caplog.text,
        label="L3_redaction_full_chain",
    )

"""L1: tools/call — error mapping, content shape, structuredContent validation."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from jsonschema import Draft202012Validator

from qencode_mcp import bridge
from qencode_mcp.config import config
from tests._support.jsonrpc import INVALID_PARAMS, single_jsonrpc_message
from tests._support.protocol import fetch_tools_list, handshake
from tests._support.tools_result import assert_tool_content_array, assert_tool_execution_error
from tests.unit._fakes.qencode import FakeQencode

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]

_SECRET = "secret123"


async def _call(mcp_client, name: str, arguments: dict, *, request_id: int = 1):
    return await mcp_client.request(
        "tools/call",
        {"name": name, "arguments": arguments},
        request_id=request_id,
    )


def _is_invalid_params(message: dict) -> bool:
    """TZ requires JSON-RPC -32602; FastMCP wraps as isError. Accept either."""
    if "error" in message and message["error"].get("code") == INVALID_PARAMS:
        return True
    result = message.get("result") or {}
    return result.get("isError") is True


async def test_unknown_tool_rejected(mcp_client) -> None:
    await handshake(mcp_client)
    message = single_jsonrpc_message(await _call(mcp_client, "no_such_tool", {}))
    assert _is_invalid_params(message), message


async def test_invalid_args_rejected_by_input_schema(mcp_client) -> None:
    await handshake(mcp_client)
    # `task_token` declared as string; passing int violates inputSchema.
    message = single_jsonrpc_message(
        await _call(mcp_client, "get_job_status", {"task_token": 123}),
    )
    assert _is_invalid_params(message), message


async def test_object_payload_is_a_normal_result_not_a_tool_error(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    # A JSON object used to fail input validation (isError) before the tool
    # ran. The call must succeed and tell the agent to retry with a string,
    # without creating a job.
    fake = FakeQencode()
    fake.register_respx(respx_router, test_config["qencode_api_base"])
    await handshake(mcp_client)
    response = await _call(
        mcp_client,
        "start_encode2_raw",
        {
            "query": {
                "source": "https://example.com/in.mp4",
                "encoder_version": 2,
                "format": [{"output": "mp4"}],
            },
            "payload": {"test": "v1-baseline"},
        },
        request_id=81,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert "string" in structured.get("error", ""), structured
    assert "task_token" not in structured
    assert fake.calls == []


async def test_tool_execution_failure_is_error(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    fake = FakeQencode()
    fake.register_respx(respx_router, test_config["qencode_api_base"])
    fake.queue_error("/v1/create_task", error_code=8, message=f"busy {_SECRET}")

    await handshake(mcp_client)
    response = await _call(
        mcp_client,
        "transcode_video",
        {"source": "https://example.com/in.mp4", "outputs": [{"output": "mp4"}]},
    )
    message = single_jsonrpc_message(response)
    assert_tool_execution_error(message, text_contains="Qencode error")
    assert _SECRET not in message["result"]["content"][0].get("text", "")


async def test_open_player_includes_per_user_license_key(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    # The portal derive mock returns ``player_license_key`` (see
    # tests/_support/mocks.py); open_player must thread it into its output so
    # the widget uses the per-user key rather than the shared env key.
    await handshake(mcp_client)
    response = await _call(
        mcp_client,
        "open_player",
        {"source_url": "https://cdn.qencode.com/out/master.mp4"},
        request_id=77,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert structured.get("license_key") == "fake-player-license-key", structured


async def test_open_player_falls_back_to_shared_license_key(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
    monkeypatch,
) -> None:
    monkeypatch.setattr(config, "QENCODE_PLAYER_LICENSE_KEY", "shared-test-key")
    # A portal that mints no per-user key must not leave the widget dead: the
    # tool falls back to the shared public site-key so playback still works.
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    respx_router.post(test_config["portal_derive_url"]).mock(
        return_value=httpx.Response(
            200,
            json={"session_token": "session-without-player-key", "expires_at": expires_at},
        )
    )
    bridge._session_cache.clear()
    try:
        await handshake(mcp_client)
        response = await _call(
            mcp_client,
            "open_player",
            {"source_url": "https://cdn.qencode.com/out/master.mp4"},
            request_id=79,
        )
    finally:
        bridge._session_cache.clear()
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert structured.get("license_key") == "shared-test-key", structured


async def test_open_player_rejects_external_url_on_strict_client(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    # Default test client is not ChatGPT -> strict CSP host. An external
    # (non-Qencode) playback URL must be rejected with actionable guidance
    # instead of opening a player the sandbox can never load.
    await handshake(mcp_client)
    response = await _call(
        mcp_client,
        "open_player",
        {"source_url": "https://repo.jellyfin.org/test/clip.mp4"},
        request_id=78,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert structured.get("license_key") is None, structured
    assert "only play videos hosted on Qencode" in (structured.get("client_note") or "")


async def test_open_player_rejects_external_url_on_chatgpt(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    # ChatGPT's widget CSP and server-side gate are both Qencode-only.
    await handshake(
        mcp_client,
        client_info={"name": "openai-chatgpt", "version": "1"},
        user_agent="openai-mcp/1.0.0",
    )
    response = await _call(
        mcp_client,
        "open_player",
        {"source_url": "https://repo.jellyfin.org/test/clip.mp4"},
        request_id=79,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert structured.get("license_key") is None, structured
    assert "only play videos hosted on Qencode" in (structured.get("client_note") or "")


async def test_open_player_rejects_external_poster_url(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    await handshake(mcp_client)
    response = await _call(
        mcp_client,
        "open_player",
        {
            "source_url": "https://cdn.qencode.com/out/master.mp4",
            "poster_url": "https://repo.jellyfin.org/test/poster.jpg",
        },
        request_id=80,
    )
    assert_tool_execution_error(single_jsonrpc_message(response), text_contains="poster_url")


async def test_open_player_accepts_media_storage_cdn_url(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    await handshake(mcp_client)
    response = await _call(
        mcp_client,
        "open_player",
        {
            "source_url": (
                "https://my-videos.media-storage.us-west.qencode.com/raw/master.mp4"
            ),
        },
        request_id=80,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert structured.get("source_url", "").startswith(
        "https://my-videos.media-storage.us-west.qencode.com/"
    )


async def test_open_player_rejects_hls_on_chatgpt_without_a_widget(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    # ChatGPT cannot play HLS in-widget, and framing the embed fails review.
    # The host still mounts the card, so return a note it can show instead of
    # an error that leaves an empty "no tool result" shell.
    await handshake(
        mcp_client,
        client_info={"name": "openai-chatgpt", "version": "1"},
        user_agent="openai-mcp/1.0.0",
    )
    response = await _call(
        mcp_client,
        "open_player",
        {
            "source_url": "https://cdn.qencode.com/out/master.m3u8",
            "source_type": "application/x-mpegURL",
        },
        request_id=80,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert structured.get("license_key") is None, structured
    assert structured.get("prefer_nested_embed") is False, structured
    assert "can't play in this chat" in (structured.get("client_note") or ""), structured


async def test_open_player_plays_public_dash_in_widget_on_claude(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    # Claude blocks ``frame-src`` but grants ``blob:`` from ui.csp, so the embed
    # is the broken path there and the widget must mount MSE itself.
    await handshake(
        mcp_client,
        client_info={"name": "claude-ai", "version": "1"},
        user_agent="Claude-User",
    )
    response = await _call(
        mcp_client,
        "open_player",
        {
            "source_url": "https://cdn.qencode.com/out/manifest.mpd",
            "source_type": "application/dash+xml",
        },
        request_id=81,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    assert (result.get("structuredContent") or {}).get("prefer_nested_embed") is False, result


async def test_open_player_rejects_a_presigned_manifest(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    # The playlist loads and its relative segments 403, so the user would watch
    # a spinner forever. This is the failure that started QCD-4467.
    await handshake(mcp_client, client_info={"name": "claude-ai", "version": "1"})
    response = await _call(
        mcp_client,
        "open_player",
        {
            "source_url": (
                "https://eu-central.s3.qencode.com/bucket/hls/master.m3u8"
                "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=deadbeef"
            )
        },
        request_id=82,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert structured.get("license_key") is None, structured
    assert "PRESIGNED manifest" in (structured.get("client_note") or ""), structured


async def _open_player_structured(mcp_client, url: str, request_id: int) -> dict:
    await handshake(mcp_client, client_info={"name": "claude-ai", "version": "1"})
    response = await _call(
        mcp_client,
        "open_player",
        {"source_url": url, "source_type": "video/mp4"},
        request_id=request_id,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    return result.get("structuredContent") or {}


async def test_open_player_shows_a_card_for_an_expired_presign(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    """QCD-4775: an expired signature (401, no CORS) gets the card, not Error 4."""
    url = (
        "https://us-west.s3-qa.qencode.com/bucket/clip.mp4"
        "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=deadbeef"
    )
    respx_router.get(url).mock(return_value=httpx.Response(401))
    structured = await _open_player_structured(mcp_client, url, 84)
    assert structured.get("license_key") is None, structured
    assert structured.get("prefer_nested_embed") is False, structured
    assert (structured.get("client_note") or "").startswith("The link has expired."), structured


async def test_open_player_shows_a_card_for_deleted_temp_storage(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    url = "https://storage-nyc3.qencode.com/tok/mp4/1-0/out.mp4"
    respx_router.get(url).mock(return_value=httpx.Response(403))
    structured = await _open_player_structured(mcp_client, url, 85)
    assert structured.get("license_key") is None, structured
    assert (structured.get("client_note") or "").startswith(
        "This temporary file is no longer available."
    ), structured


async def test_open_player_leaves_a_live_qencode_file_playable(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    url = "https://cdn.qencode.com/out/live.mp4"
    respx_router.get(url).mock(return_value=httpx.Response(206))
    structured = await _open_player_structured(mcp_client, url, 86)
    assert structured.get("license_key"), structured
    assert not structured.get("client_note"), structured


async def test_open_player_plays_when_the_probe_cannot_connect(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    """A flaky host must never block a working video: probe errors mean play."""
    url = "https://cdn.qencode.com/out/flaky.mp4"
    respx_router.get(url).mock(side_effect=httpx.ConnectTimeout("slow"))
    structured = await _open_player_structured(mcp_client, url, 87)
    assert structured.get("license_key"), structured


async def test_open_player_rejects_quicktime_mov(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    await handshake(mcp_client, client_info={"name": "claude-ai", "version": "1"})
    response = await _call(
        mcp_client,
        "open_player",
        {
            "source_url": (
                "https://storage-nyc3.qencode.com/tok/repack/1/out.mov"
            )
        },
        request_id=83,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert structured.get("license_key") is None, structured
    assert "QuickTime / .mov" in (structured.get("client_note") or ""), structured


async def test_open_player_notes_collapsed_widget_on_cursor(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    # Cursor puts the widget inside a tool-call block that starts collapsed, so
    # the user sees an answer claiming a video opened and no video. The tool
    # ships a note the agent is instructed to relay.
    await handshake(
        mcp_client,
        client_info={"name": "cursor-vscode", "version": "1"},
        user_agent="Cursor/3.14.7 (win32 x64)",
    )
    response = await _call(
        mcp_client,
        "open_player",
        {"source_url": "https://cdn.qencode.com/out/master.mp4"},
        request_id=81,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert "expand" in (structured.get("client_note") or "").lower(), structured

    # The declared output schema is closed (`additionalProperties: false`), so a
    # field added to the returned dict but not to `tool_output_schemas.py` makes
    # strict clients reject every call — that shipped once already. The server
    # already fails such a call, which makes every test here go red at once;
    # validating explicitly names the offending field instead.
    tools = {t["name"]: t for t in await fetch_tools_list(mcp_client)}
    Draft202012Validator(tools["open_player"]["outputSchema"]).validate(structured)


async def test_open_player_omits_client_note_on_other_hosts(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    # The note is host-specific: a client that shows the widget normally must
    # not be told to instruct the user to expand anything.
    await handshake(mcp_client)
    response = await _call(
        mcp_client,
        "open_player",
        {"source_url": "https://cdn.qencode.com/out/master.mp4"},
        request_id=82,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    structured = result.get("structuredContent") or {}
    assert structured.get("client_note") is None, structured


async def test_structured_content_matches_output_schema(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    fake = FakeQencode()
    fake.register_respx(respx_router, test_config["qencode_api_base"])
    token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
        "task_token"
    ]

    await handshake(mcp_client)
    tools = {t["name"]: t for t in await fetch_tools_list(mcp_client)}
    schema = tools["get_job_status"]["outputSchema"]

    response = await _call(mcp_client, "get_job_status", {"task_token": token}, request_id=99)
    result = single_jsonrpc_message(response)["result"]
    assert_tool_content_array(result)
    if "structuredContent" in result:
        Draft202012Validator(schema).validate(result["structuredContent"])


async def test_transcode_slug_comes_from_user_agent_on_stateless_transport(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    """``initialize`` clientInfo does not survive ``stateless_http``.

    Handshake names the client ``qencode-mcp-test``; the later ``tools/call``
    is a new connection with an empty session. The slug must come from the
    User-Agent product token — the same signal ``_client_identity`` already
    uses for player host gates.
    """
    fake = FakeQencode()
    fake.register_respx(respx_router, test_config["qencode_api_base"])
    await handshake(
        mcp_client,
        client_info={"name": "qencode-mcp-test", "version": "0.0.0"},
        user_agent="openai-mcp/1.0.0",
    )
    response = await _call(
        mcp_client,
        "transcode_video",
        {"source": "https://example.com/in.mp4", "outputs": [{"output": "mp4"}]},
        request_id=110,
    )
    result = single_jsonrpc_message(response)["result"]
    assert result.get("isError") is not True, result
    encode_calls = [c for c in fake.calls if c.path.endswith("/v1/start_encode2")]
    assert encode_calls, fake.calls
    wrapper = json.loads(encode_calls[0].data["query"])
    assert wrapper["_mcp_client"] == "openai-mcp"
    assert wrapper["_mcp_client_id"] == "test-mcp-client"

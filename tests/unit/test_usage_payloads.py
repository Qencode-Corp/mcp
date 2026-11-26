"""L2: debug payload serialisation for ClickHouse args/result/error columns."""

from __future__ import annotations

import json

import pytest

from qencode_mcp.errors import QencodeAPIError
from qencode_mcp.secrets_filter import REDACTION
from qencode_mcp.usage.payloads import (
    ARGS_JSON_MAX_BYTES,
    ERROR_MESSAGE_MAX_BYTES,
    RESULT_JSON_MAX_BYTES,
    format_error_message,
    serialize_args_json,
    serialize_debug_json,
    serialize_result_json,
    truncate_utf8,
)

pytestmark = pytest.mark.unit

_FAKE_JWT = (
    "eyJhbGciOiJFUzI1NiIsImtpZCI6ImZha2UifQ"
    ".eyJpc3MiOiJodHRwczovL3Rlc3QvIn0"
    ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)


def test_args_keep_source_and_destination_url() -> None:
    blob = serialize_args_json(
        {
            "source": "https://cdn.example.com/in.mp4?token=cdn-token-value",
            "outputs": [
                {
                    "output": "mp4",
                    "destination": {
                        "url": "s3://bucket/out.mp4",
                        "key": "AKIAIOSFODNN7EXAMPLE",
                        "secret": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                    },
                }
            ],
        }
    )
    parsed = json.loads(blob)
    assert parsed["source"] == "https://cdn.example.com/in.mp4?token=cdn-token-value"
    dest = parsed["outputs"][0]["destination"]
    assert dest["url"] == "s3://bucket/out.mp4"
    assert dest["key"] == REDACTION
    assert dest["secret"] == REDACTION
    assert "AKIAIOSFODNN7EXAMPLE" not in blob
    assert "wJalrXUtnFEMI" not in blob


def test_storage_object_key_is_kept() -> None:
    """Storage-tool ``key`` is an object path, not an AWS access key."""
    blob = serialize_args_json(
        {"bucket": "my-bucket", "key": "path/to/file.mp4", "expires": 300}
    )
    parsed = json.loads(blob)
    assert parsed["key"] == "path/to/file.mp4"
    assert parsed["bucket"] == "my-bucket"


def test_empty_args_are_empty_string() -> None:
    assert serialize_args_json(None) == ""
    assert serialize_args_json({}) == ""


def test_jwt_in_string_field_is_redacted() -> None:
    blob = serialize_args_json({"note": f"auth failed {_FAKE_JWT}"})
    assert _FAKE_JWT not in blob
    assert REDACTION in blob


def test_truncate_does_not_split_multibyte_char() -> None:
    # "é" is two UTF-8 bytes. Cap 20 = 5-byte prefix budget + 15-byte mark;
    # 5 bytes would land inside an "é", so the helper must drop the orphan byte.
    clipped = truncate_utf8("é" * 40, max_bytes=20)
    assert clipped.endswith("\n…[truncated]")
    assert clipped.startswith("é")
    assert len(clipped.encode("utf-8")) <= 20
    clipped.encode("utf-8").decode("utf-8")  # round-trip must not raise


def test_result_prefers_structured_tuple() -> None:
    structured = {"task_token": "abc", "status": "completed"}
    blob = serialize_result_json(([{"text": "ignore me"}], structured))
    assert json.loads(blob) == structured


def test_result_none_is_empty() -> None:
    assert serialize_result_json(None) == ""


def test_error_message_empty_on_success() -> None:
    assert format_error_message(None) == ""


def test_error_message_includes_qencode_description() -> None:
    exc = QencodeAPIError(
        19,
        message="Stream object should be specified",
        response={
            "error": 19,
            "error_description": "Stream object should be specified for HLS",
        },
    )
    text = format_error_message(exc)
    assert "Qencode error 19" in text
    assert "Stream object should be specified for HLS" in text


def test_stream_key_is_redacted() -> None:
    blob = serialize_result_json(
        {"stream": {"id": "s1", "stream_key": "super-secret-key", "name": "show"}}
    )
    parsed = json.loads(blob)
    assert parsed["stream"]["stream_key"] == REDACTION
    assert parsed["stream"]["name"] == "show"
    args = serialize_args_json(
        {"stream_id": "s1", "simulcast_stream_key": "yt-key", "simulcast_url": "rtmp://a/live"}
    )
    parsed_args = json.loads(args)
    assert parsed_args["simulcast_stream_key"] == REDACTION
    assert parsed_args["simulcast_url"] == "rtmp://a/live"


def test_serialize_debug_json_respects_cap() -> None:
    blob = serialize_debug_json({"pad": "y" * 500}, max_bytes=80)
    assert blob.endswith("\n…[truncated]")
    assert len(blob.encode("utf-8")) <= 80


def test_caps_match_existing_ceilings() -> None:
    from qencode_mcp.dos import MAX_REQUEST_BYTES
    from qencode_mcp.results import MAX_RESULT_BYTES

    assert ARGS_JSON_MAX_BYTES == MAX_REQUEST_BYTES
    assert RESULT_JSON_MAX_BYTES == MAX_RESULT_BYTES
    assert ERROR_MESSAGE_MAX_BYTES == 64 * 1024


# ---------------------------------------------------------------------------
# QCD-5490 (part C): DRM key material must not be stored.
# ---------------------------------------------------------------------------

_DRM_CONTAINERS = ("encryption", "cenc_drm", "fps_drm")


@pytest.mark.parametrize("container", _DRM_CONTAINERS)
def test_drm_content_key_is_redacted_but_kid_and_iv_are_kept(container: str) -> None:
    args = {
        "query": {
            "format": [
                {
                    "output": "advanced_hls",
                    "destination": {"url": "s3://us-west.s3.qencode.com/b/hls"},
                    container: {
                        "key": "c608c2426e4e7520b8b50f0b825f6e52",
                        "key_id": "e2b281bafba58760cfa65ae6f3ddd630",
                        "iv": "34773976613968717467636c65756531",
                    },
                }
            ]
        }
    }
    out = serialize_args_json(args)

    assert "c608c2426e4e7520b8b50f0b825f6e52" not in out
    drm = json.loads(out)["query"]["format"][0][container]
    assert drm["key"] == REDACTION
    # Kept on purpose: not secrets, and useful when debugging a failed job.
    assert drm["key_id"] == "e2b281bafba58760cfa65ae6f3ddd630"
    assert drm["iv"] == "34773976613968717467636c65756531"
    assert "s3://us-west.s3.qencode.com/b/hls" in out


def test_doverunner_watermark_credentials_are_redacted() -> None:
    args = {
        "query": {
            "format": [
                {
                    "forensic_watermark": {
                        "doverunner_wm_key": "wm-secret-value",
                        "doverunner_access_key": "access-secret-value",
                    }
                }
            ]
        }
    }
    out = serialize_args_json(args)
    assert "wm-secret-value" not in out
    assert "access-secret-value" not in out


def test_plain_key_outside_drm_nodes_is_kept() -> None:
    """A storage object ``key`` and an ``iv``-less ``key`` stay readable."""
    out = serialize_args_json({"bucket": "b", "key": "videos/in.mp4"})
    assert json.loads(out)["key"] == "videos/in.mp4"


def _json_blocks(text: str) -> list[object]:
    import re

    blocks: list[object] = []
    for raw in re.findall(r"```json\s*(.*?)```", text, flags=re.DOTALL):
        try:
            blocks.append(json.loads(raw))
        except ValueError:
            continue  # elided examples ("...") are not parseable
    return blocks


def _secret_values(node: object, parent: str = "") -> list[str]:
    """Values that must never be stored, found in a recipe example payload."""
    found: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            is_secret = k in ("doverunner_wm_key", "doverunner_access_key") or (
                k == "key" and parent in _DRM_CONTAINERS
            )
            if is_secret and isinstance(v, str) and v:
                found.append(v)
            else:
                found.extend(_secret_values(v, k))
    elif isinstance(node, list):
        for item in node:
            found.extend(_secret_values(item, parent))
    return found


def test_drm_recipe_payloads_leave_no_key_material() -> None:
    """Run every DRM recipe example through ``serialize_args_json``."""
    from pathlib import Path

    import qencode_mcp

    recipes = Path(qencode_mcp.__file__).parent / "docs" / "recipes"
    checked = 0
    for path in sorted(recipes.glob("drm_*.md")):
        for block in _json_blocks(path.read_text(encoding="utf-8")):
            secrets_in_block = _secret_values(block)
            if not secrets_in_block:
                continue
            stored = serialize_args_json({"query": block})
            for secret in secrets_in_block:
                assert secret not in stored, f"{path.name}: {secret!r} was stored"
            checked += 1
    assert checked >= 4, "expected DRM recipes with key material to be exercised"

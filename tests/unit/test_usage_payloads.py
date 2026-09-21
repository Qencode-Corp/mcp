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

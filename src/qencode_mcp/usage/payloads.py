"""Serialize tool args / results / errors for ClickHouse debug columns.

The analytics columns on ``tool_usage`` stay coarse (QCD-4520 descriptors +
``args_hash``). These helpers fill ``args_json`` / ``result_json`` /
``error_message`` so an operator can see what the agent sent and what came
back. Caps match existing request/result ceilings so a payload the RS already
accepted is stored in full; only pathological results are clipped.

Redaction is deliberately narrow:

* Known credential *field names* (``secret``, destination ``key``, …) are
  replaced with :data:`~qencode_mcp.secrets_filter.REDACTION`. Object-path
  ``key`` on storage tools is kept — it is not a sibling of ``secret`` and
  not nested under ``destination``.
* PEM / JWT / ``Bearer`` tokens are scrubbed via ``redact_known_secrets``.
* Source URLs, ``destination.url``, output URLs, and presigned query strings
  are kept. The form-encoded ``token=`` pattern is skipped on JSON blobs so
  a CDN ``?token=`` query is not mistaken for a session token.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from ..dos import MAX_REQUEST_BYTES
from ..errors import QencodeAPIError
from ..results import MAX_RESULT_BYTES
from ..secrets_filter import REDACTION, redact_known_secrets

# Hard ceilings: args match the HTTP body cap; results match fetch_job_result;
# error text is generous because Qencode may echo a bad snippet.
ARGS_JSON_MAX_BYTES: int = MAX_REQUEST_BYTES  # 1 MiB
RESULT_JSON_MAX_BYTES: int = MAX_RESULT_BYTES  # 5 MiB
ERROR_MESSAGE_MAX_BYTES: int = 64 * 1024

_TRUNCATION_MARK = "\n…[truncated]"

# Field names whose *values* are credentials. Compared case-insensitively.
# ``key`` is special — see ``_is_credential_field``.
_ALWAYS_REDACT_KEYS: frozenset[str] = frozenset(
    {
        "secret",
        "password",
        "access_key",
        "secret_key",
        "aws_access_key_id",
        "aws_secret_access_key",
        "private_key",
        "session_token",
        "authorization",
        "api_key",
        # Live streaming (QCD-4904). The OBS key is returned to the user by
        # get_live_stream_key; it must not land in ClickHouse. The simulcast
        # key is a tool argument and is never part of the portal response.
        "stream_key",
        "simulcast_stream_key",
        # DoveRunner forensic watermark credentials (QCD-5490, recipes drm_*).
        "doverunner_access_key",
        "doverunner_wm_key",
    }
)

# Format-entry nodes whose ``key`` is the content-encryption key (QCD-5490).
# ``iv`` and ``key_id`` are deliberately kept: the KID is published in the
# manifest and the IV travels in the clear, and both help debug a failed job.
# URLs, ids and ``user_sub`` are kept on purpose for the same reason.
_DRM_KEY_PARENTS: frozenset[str] = frozenset({"encryption", "cenc_drm", "fps_drm", "drm"})


def serialize_args_json(arguments: dict[str, Any] | None) -> str:
    """MCP ``tools/call`` arguments as JSON, or ``""`` when there are none."""
    try:
        if not arguments:
            return ""
        return serialize_debug_json(arguments, ARGS_JSON_MAX_BYTES)
    except Exception:
        return ""


def serialize_result_json(result: Any) -> str:
    """Tool result as JSON, or ``""`` when the call returned nothing."""
    try:
        if result is None:
            return ""
        payload = _prefer_structured(result)
        return serialize_debug_json(payload, RESULT_JSON_MAX_BYTES)
    except Exception:
        return ""


def format_error_message(exc: BaseException | None) -> str:
    """Exception text (+ Qencode ``error_description``) for a failed call.

    Empty on success (``exc is None``). No traceback. Never raises.
    """
    try:
        if exc is None:
            return ""
        original = _unwrap_exc(exc)
        parts: list[str] = []
        text = str(original)
        if text:
            parts.append(text)
        if isinstance(original, QencodeAPIError):
            extras: list[str] = []
            if original.api_message:
                extras.append(str(original.api_message))
            desc = original.response.get("error_description")
            if isinstance(desc, str) and desc:
                extras.append(desc)
            for extra in extras:
                if extra and extra not in parts:
                    parts.append(extra)
        if not parts:
            return ""
        blob = redact_known_secrets(" | ".join(parts))
        return truncate_utf8(blob, ERROR_MESSAGE_MAX_BYTES)
    except Exception:
        return ""


def serialize_debug_json(value: Any, max_bytes: int) -> str:
    """Scrub credentials, dump JSON, redact PEM/JWT/Bearer, cap at ``max_bytes``."""
    scrubbed = _scrub_credentials(value)
    try:
        text = json.dumps(
            scrubbed, ensure_ascii=False, default=str, separators=(",", ":")
        )
    except Exception:
        text = str(scrubbed)
    text = redact_known_secrets(text, form_tokens=False)
    return truncate_utf8(text, max_bytes)


def truncate_utf8(text: str, max_bytes: int, *, mark: str = _TRUNCATION_MARK) -> str:
    """Keep a UTF-8 prefix such that ``prefix + mark`` fits in ``max_bytes``."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    encoded_mark = mark.encode("utf-8")
    if max_bytes <= len(encoded_mark):
        return mark.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
    prefix = _clip_incomplete_utf8(raw[: max_bytes - len(encoded_mark)])
    return prefix.decode("utf-8") + mark


def _prefer_structured(result: Any) -> Any:
    """Prefer the structured dict from an MCPServer ``(content, structured)`` tuple."""
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], dict):
        return result[1]
    return result


def _scrub_credentials(obj: Any, *, parent_key: str = "") -> Any:
    """Return a copy with credential field values replaced by ``REDACTION``."""
    if isinstance(obj, dict):
        keys_lower = {str(k).casefold() for k in obj}
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = k if isinstance(k, str) else str(k)
            if _is_credential_field(ks, keys_lower, parent_key):
                out[ks] = REDACTION
            else:
                out[ks] = _scrub_credentials(v, parent_key=ks)
        return out
    if isinstance(obj, list):
        return [_scrub_credentials(item, parent_key=parent_key) for item in obj]
    if isinstance(obj, tuple):
        return [_scrub_credentials(item, parent_key=parent_key) for item in obj]
    return obj


def _is_credential_field(name: str, keys_lower: set[str], parent_key: str) -> bool:
    folded = name.casefold()
    if folded in _ALWAYS_REDACT_KEYS:
        return True
    # ``destination.key`` is an AWS access key. Storage-tool ``key`` is an
    # object path — keep it unless this dict also carries ``secret``.
    return folded == "key" and (
        parent_key.casefold() in _DRM_KEY_PARENTS | {"destination"} or "secret" in keys_lower
    )


def _unwrap_exc(exc: BaseException) -> BaseException:
    """Return the original tool exception behind MCPServer's ``ToolError`` wrap."""
    if isinstance(exc, ToolError) and exc.__cause__ is not None:
        return exc.__cause__
    return exc


def _clip_incomplete_utf8(prefix: bytes) -> bytes:
    """Drop a trailing incomplete UTF-8 sequence so ``decode`` cannot fail."""
    while prefix:
        last = prefix[-1]
        if last & 0x80 == 0:
            break
        if last & 0xC0 == 0xC0:
            prefix = prefix[:-1]
            break
        prefix = prefix[:-1]
    return prefix

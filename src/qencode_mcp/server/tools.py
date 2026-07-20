"""MCP tool definitions for the Qencode Transcoding API.

Each tool enforces OAuth scopes, derives a per-user session token via the
portal bridge, and proxies to the Qencode API client.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.types import ToolAnnotations

from .. import docs as docs_module
from ..auth import AccessTokenWithClaims
from ..bridge import derive_session_token, derive_storage_access
from ..client import QencodeClient
from ..dos import MAX_POLLS
from ..sanitize import sanitize_qencode_payload
from ..ssrf import (
    assert_safe_source_url,
    assert_safe_status_url,
    assert_safe_storage_endpoint,
)
from ..storage import stream_source_to_presigned_put
from .app import mcp
from .schema_strict import harden_registered_tool_schemas

# Regions Qencode Media Storage buckets can live in (contract §2 enum).
_STORAGE_REGIONS = ("us-west", "eu-central")

# Presigned-URL TTL bounds the portal clamps to; mirror them so the agent gets a
# clear error instead of a silent server-side clamp (contract §4.4/§4.5).
_STORAGE_EXPIRES_MIN = 300
_STORAGE_EXPIRES_MAX = 600

TERMINAL_STATUSES = {"completed", "error", "failed"}


_ACCEPTED_OUTPUT_VALUES = {
    "mp4", "webm", "advanced_hls", "advanced_dash", "webm_dash", "repack",
    "mp3", "m4a", "hls_audio", "flac", "gif",
    "thumbnail", "thumbnails", "smart_thumbnail",
    "metadata", "speech_to_text", "vmaf",
    "video_intelligence", "ai_detection",
}

# Source-URL schemes Qencode currently accepts. FTP/SFTP intentionally rejected
# here — the API used to accept them but routinely fails on auth, and the
# rejection at the tool boundary gives the agent a clear actionable error
# instead of an opaque upstream timeout.
_ACCEPTED_SOURCE_SCHEMES = ("https://", "http://", "s3://", "tus:")

# Outputs that must run on encoder v1 when present (see qencode://recipe/vmaf_quality).
_ENCODER_VERSION_1_OUTPUTS = frozenset({"vmaf"})

_VIDEO_INTELLIGENCE_MODES = frozenset({
    "description",
    "categorization",
    "moderation",
    "search",
    "custom",
})

# =============================================================================
# REQUIRED FOR EVERY TOOL (S1 — hard gate for Claude Connectors + ChatGPT Apps)
# -----------------------------------------------------------------------------
# Every `@mcp.tool` MUST be registered with `annotations=_annot(<title>, <hints>)`:
#   • <title>  — a short, human-readable label (e.g. "Get job status"). Required
#                by the Claude/ChatGPT directory review; a tool without a title
#                is rejected. It is distinct from the snake_case tool `name`.
#   • <hints>  — one of the hint sets below, picked by the tool's behavior:
#                _WRITE_OPEN  → creates/modifies remote state (readOnlyHint=False)
#                _READ_OPEN   → read-only, hits the network (idempotent, safe retry)
#                _READ_LOCAL  → read-only, no external calls (openWorldHint=False)
# When adding a new tool: also add its name + the four hint keys to
# tests/protocol/annotations.expected.json (the discovery test fails otherwise),
# and never use a bare/underscore-prefixed dict — always the ToolAnnotations
# object produced by `_annot(...)`.
# =============================================================================

# Hint sets reviewed in tests/protocol/annotations.expected.json — update both
# when behavior changes. The four hint keys are the security-gating contract;
# `title` is an additive human-readable label (required by Claude/ChatGPT, S1).
_WRITE_OPEN: dict[str, bool] = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": False,
    "openWorldHint": True,
}
_READ_OPEN: dict[str, bool] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": True,
}
_READ_LOCAL: dict[str, bool] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


def _annot(title: str, hints: dict[str, bool]) -> ToolAnnotations:
    """Build a ToolAnnotations with a human-readable title plus the standard hints."""
    return ToolAnnotations(title=title, **hints)


_client: QencodeClient | None = None


def _get_client() -> QencodeClient:
    global _client
    if _client is None:
        _client = QencodeClient()
    return _client


async def _user_context() -> tuple[str, str]:
    """Returns (user_sub, qencode_project_id) from the validated bearer token."""
    token = get_access_token()
    if not isinstance(token, AccessTokenWithClaims):
        raise RuntimeError("missing authenticated user context")
    if not token.sub or not token.qencode_project_id:
        raise RuntimeError("token is missing required claims (sub / qencode.project_id)")
    return token.sub, token.qencode_project_id


def _require_scope(scope: str) -> None:
    token = get_access_token()
    if not token or scope not in (token.scopes or []):
        raise RuntimeError(f"required scope missing: {scope}")


def _validate_source(source: Any) -> None:
    """Reject obviously-bad `source` values before any upstream call.

    Three motivations:
    1. Saves the user from a long round-trip to discover that "not-a-url"
       was never going to work; the API returns a confusing generic error.
    2. Prevents a class of injection-shaped surprises (newlines, shell
       metacharacters) by enforcing a known scheme prefix at the boundary.
    3. **SSRF defence** — reject `source` values that point at the
       Resource Server's own loopback, RFC1918 / link-local space, or
       cloud metadata endpoints. See ``src/qencode_mcp/ssrf.py`` for
       the full ruleset and the documented limitations (no DNS
       resolution, no octal IPv4). Anchored at MCP05 in
       ``docs/security/THREAT_MODEL.md`` (T2).
    """
    if not isinstance(source, str) or not source.strip():
        raise ValueError("`source` is required and must be a non-empty string.")
    if not source.startswith(_ACCEPTED_SOURCE_SCHEMES):
        raise ValueError(
            f"`source` must start with one of {_ACCEPTED_SOURCE_SCHEMES} "
            f"(got: {source!r}). For uploads pass the upload URL from a "
            f"prior `create_task`; for cloud sources use s3://; for direct "
            f"links use https://."
        )
    # SSRF check applies only to network-fetched schemes; s3 / tus are
    # opaque to us and are validated by upstream / portal flows.
    if source.startswith(("http://", "https://")):
        assert_safe_source_url(source)


def _validate_outputs_shape(outputs: list[dict[str, Any]]) -> None:
    """Catch the common `format`/`output` inversion before it hits the API.

    Agents frequently produce `[{"format": "mp4", ...}]` instead of the correct
    `[{"output": "mp4", ...}]`. The Qencode API would just say "missing
    required field" which doesn't help the agent recover. Surface a clear,
    self-explaining error instead.
    """
    if not outputs:
        raise ValueError(
            "`outputs` must contain at least one format-spec object, e.g. "
            "[{'output': 'mp4', 'video_codec': 'libx264', 'audio_codec': "
            "'libfdk_aac', 'resolution': 720, 'optimize_bitrate': 1}]."
        )
    for i, entry in enumerate(outputs):
        if not isinstance(entry, dict):
            raise ValueError(
                f"outputs[{i}] must be a dict (a format-spec object), got "
                f"{type(entry).__name__}."
            )
        if "output" not in entry:
            wrong_key = (
                "format"
                if "format" in entry and isinstance(entry["format"], str)
                else None
            )
            hint = (
                f" You included `\"format\": {entry['format']!r}` — rename "
                f"that key to `output`. The OUTER array is `format`; the "
                f"INNER type field is `output`."
                if wrong_key
                else " Add an `output` field with one of: "
                + ", ".join(sorted(_ACCEPTED_OUTPUT_VALUES))
                + "."
            )
            raise ValueError(
                f"outputs[{i}] is missing the required `output` field." + hint
            )
        if entry["output"] not in _ACCEPTED_OUTPUT_VALUES:
            raise ValueError(
                f"outputs[{i}].output is {entry['output']!r}; must be one of: "
                + ", ".join(sorted(_ACCEPTED_OUTPUT_VALUES))
            )
        _validate_output_specific_fields(i, entry)


def _validate_output_specific_fields(index: int, entry: dict[str, Any]) -> None:
    """Catch output-type-specific required fields before they hit the API."""
    output = entry["output"]
    if output == "vmaf":
        if not entry.get("distorted"):
            raise ValueError(
                f"outputs[{index}] has output 'vmaf' but is missing a non-empty "
                f"`distorted` URL. `source` is the reference (original) video; "
                f"`distorted` is the encoded/degraded version to score. See "
                f"qencode://recipe/vmaf_quality."
            )
    elif output == "video_intelligence":
        mode = entry.get("mode")
        if not mode:
            features_hint = (
                " Rename `features` to `mode` (e.g. \"description\")."
                if "features" in entry
                else ""
            )
            raise ValueError(
                f"outputs[{index}] has output 'video_intelligence' but is missing "
                f"required `mode`. Valid values: "
                + ", ".join(sorted(_VIDEO_INTELLIGENCE_MODES))
                + f".{features_hint} See qencode://recipe/video_intelligence."
            )
        if mode not in _VIDEO_INTELLIGENCE_MODES:
            raise ValueError(
                f"outputs[{index}].mode is {mode!r}; must be one of: "
                + ", ".join(sorted(_VIDEO_INTELLIGENCE_MODES))
                + ". See qencode://recipe/video_intelligence."
            )
        if mode == "custom" and not entry.get("prompt"):
            raise ValueError(
                f"outputs[{index}] has mode 'custom' but is missing a non-empty "
                f"`prompt`. Custom mode runs your question against the video — "
                f"supply `prompt` (e.g. \"Extract the license plate number\"). "
                f"See qencode://recipe/video_intelligence."
            )
        if mode == "search" and not (entry.get("prompt") or entry.get("media_prompt")):
            raise ValueError(
                f"outputs[{index}] has mode 'search' but neither `prompt` (text) "
                f"nor `media_prompt` (image URL) is set — at least one is required "
                f"to describe what to search for. See "
                f"qencode://recipe/video_intelligence."
            )
        # `media_prompt` is a URL Qencode fetches — same SSRF surface as
        # `source`, so re-run the boundary check before forwarding upstream.
        media_prompt = entry.get("media_prompt")
        if isinstance(media_prompt, str) and media_prompt.strip():
            assert_safe_source_url(media_prompt)


def _default_encoder_version(outputs: list[dict[str, Any]]) -> int:
    """Pick encoder_version when the caller omits it (``transcode_video`` only)."""
    output_types = {
        entry["output"]
        for entry in outputs
        if isinstance(entry, dict) and isinstance(entry.get("output"), str)
    }
    if output_types & _ENCODER_VERSION_1_OUTPUTS:
        return 1
    return 2


def _build_transcode_query(source: str, outputs: list[dict[str, Any]]) -> dict[str, Any]:
    """Assemble the inner ``query`` object for ``transcode_video``."""
    query: dict[str, Any] = {"source": source, "format": outputs}
    query.setdefault("encoder_version", _default_encoder_version(outputs))
    return query


_STATUS_ARRAY_FIELDS = ("videos", "images", "audios", "texts", "warnings")


def _normalize_status_payload(status: dict[str, Any]) -> dict[str, Any]:
    """Coerce upstream ``null`` output arrays to ``[]`` for MCP output validation."""
    if not status:
        return status
    normalized = dict(status)
    for key in _STATUS_ARRAY_FIELDS:
        if normalized.get(key) is None:
            normalized[key] = []
    return normalized


@mcp.tool(annotations=_annot("Submit transcoding job", _WRITE_OPEN))
async def transcode_video(
    source: str,
    outputs: list[dict[str, Any]],
    payload: str | None = None,
) -> dict[str, Any]:
    """Submit a transcoding job.

    Args:
        source: URL of the input video (https://, s3://, or `tus:<uuid>`).
        outputs: list of format-spec dicts. Each MUST have an `output` field
            whose value is one of: mp4, webm, advanced_hls, advanced_dash,
            webm_dash, repack, mp3, m4a, hls_audio, flac, gif, thumbnail,
            thumbnails, smart_thumbnail, metadata, speech_to_text, vmaf,
            video_intelligence, ai_detection.
            The OUTER array is named `format` in the Qencode schema (this
            tool wraps it for you). The INNER STRING field naming the type
            is `output` — NOT `format`. This is the most common composition
            mistake. Example of a valid entry:
                {
                    "output": "mp4",
                    "video_codec": "libx264",
                    "audio_codec": "libfdk_aac",
                    "resolution": 720,
                    "optimize_bitrate": 1,
                    "audio_bitrate": 128,
                    "destination": {"url": "s3://..."}
                }
            For HLS/DASH ABR, put per-rendition params on each entry of an
            inner `stream[]` array (not on the format object directly).
            Output-specific required fields (see matching recipe):
                vmaf — `distorted` URL of the encoded video; `source` is the
                    reference original (encoder v1 is auto-selected).
                video_intelligence — `mode` one of description, categorization,
                    moderation, search, custom (NOT `features`). Source must be
                    https:// and meet duration minimums (description etc. ≥10s,
                    search ≥4s) — check via metadata or tell user if too short.
            Example vmaf entry:
                {
                    "output": "vmaf",
                    "distorted": "https://example.com/encoded.mp4",
                    "destination": {"url": "s3://.../vmaf.json"}
                }
            Example video_intelligence entry:
                {
                    "output": "video_intelligence",
                    "mode": "description",
                    "destination": {"url": "s3://.../vi/"}
                }
        payload: optional opaque string echoed back in callbacks.

    `encoder_version` is injected automatically when omitted: `2` by default,
    `1` when any output is `vmaf`. Stitch jobs (multi-source `stitch` array)
    are not supported here — use `start_encode2_raw` with `encoder_version: 1`
    per `qencode://recipe/stitching`.

    Other composition defaults in this server's instructions (libfdk_aac,
    optimize_bitrate, per-stream ABR params, etc.) still belong in each
    `outputs[]` entry — consult the matching recipe via
    `search_qencode_docs` + `fetch_qencode_doc` before submitting.
    """
    _require_scope("transcoding:write")
    _validate_source(source)
    _validate_outputs_shape(outputs)
    user_sub, project_id = await _user_context()
    session_token = await derive_session_token(user_sub, project_id)
    client = _get_client()
    task = await client.create_task(session_token)
    query = _build_transcode_query(source, outputs)
    started = await client.start_encode2(session_token, task["task_token"], query, payload=payload)
    return sanitize_qencode_payload(
        {
            "task_token": task["task_token"],
            "status_url": started.get("status_url"),
            "upload_url": task.get("upload_url"),
        }
    )


@mcp.tool(annotations=_annot("Get job status", _READ_OPEN))
async def get_job_status(task_token: str) -> dict[str, Any]:
    """Fetch the current status of a transcoding job."""
    _require_scope("transcoding:read")
    user_sub, project_id = await _user_context()
    session_token = await derive_session_token(user_sub, project_id)
    return sanitize_qencode_payload(
        _normalize_status_payload(
            await _get_client().status(session_token, task_token)
        )
    )


@mcp.tool(annotations=_annot("Get detailed job status", _READ_OPEN))
async def get_job_status_detailed(task_token: str) -> dict[str, Any]:
    """Fetch the full, authoritative status of a transcoding job.

    Like `get_job_status`, but follows the job's per-job master
    `status_url` for the complete detail set: per-rendition output URLs,
    sizes, bitrates, durations, and any `warnings`. Use this once a job is
    finishing/finished (e.g. after `wait_for_job` returns `completed`) when
    you need the concrete output artefacts rather than just the overall
    `status`/`percent`.

    Flow: the compact `/v1/status` is queried first to learn the
    `status_url`; if present and safe, the master endpoint is queried for
    the detailed view. If a job has no `status_url` yet (e.g. still
    queued) or the URL fails the SSRF host check, the compact status is
    returned unchanged — this tool never errors where `get_job_status`
    would have succeeded.
    """
    _require_scope("transcoding:read")
    user_sub, project_id = await _user_context()
    session_token = await derive_session_token(user_sub, project_id)
    client = _get_client()
    basic = await client.status(session_token, task_token)
    status_url = basic.get("status_url") if isinstance(basic, dict) else None
    if isinstance(status_url, str) and status_url.strip():
        try:
            assert_safe_status_url(status_url)
        except ValueError:
            # The master URL failed the SSRF host check (loopback / private /
            # metadata). Don't follow it — the compact status is the safe
            # fallback and an agent still gets structured data.
            return sanitize_qencode_payload(_normalize_status_payload(basic))
        detailed = await client.status_at_url(session_token, status_url, task_token)
        return sanitize_qencode_payload(_normalize_status_payload(detailed))
    return sanitize_qencode_payload(_normalize_status_payload(basic))


@mcp.tool(annotations=_annot("Wait for job to finish", _READ_OPEN))
async def wait_for_job(
    task_token: str,
    timeout_seconds: float = 600.0,
    poll_interval: float = 5.0,
) -> dict[str, Any]:
    """Poll a transcoding job until it reaches a terminal state or times out.

    Three independent exit conditions, in priority order:

    1. The upstream reports a terminal status (``completed`` / ``error``
       / ``failed``) or an explicit ``error`` field.
    2. The wall-clock deadline derived from ``timeout_seconds`` is
       reached.
    3. **MCP10 cap** — iterations exceed ``dos.MAX_POLLS``. This guards
       against a malicious or buggy caller passing
       ``timeout_seconds=1e9`` (or a poll_interval clamped down by
       another bug) and pinning an event-loop slot indefinitely. The
       cap returns the last observed status so the caller still gets
       structured data, just earlier than they asked for.
    """
    _require_scope("transcoding:read")
    poll_interval = max(poll_interval, 1.0)
    deadline = time.monotonic() + timeout_seconds
    user_sub, project_id = await _user_context()
    client = _get_client()
    last: dict[str, Any] = {}
    polls = 0
    while True:
        # Re-derive each iteration so a long wait survives a session-token expiry.
        session_token = await derive_session_token(user_sub, project_id)
        last = await client.status(session_token, task_token)
        polls += 1
        status = last.get("status")
        if status in TERMINAL_STATUSES or last.get("error"):
            return sanitize_qencode_payload(_normalize_status_payload(last))
        if time.monotonic() >= deadline:
            return sanitize_qencode_payload(_normalize_status_payload(last))
        if polls >= MAX_POLLS:
            # Hard ceiling — see MAX_POLLS in src/qencode_mcp/dos.py.
            return sanitize_qencode_payload(_normalize_status_payload(last))
        await asyncio.sleep(poll_interval)


@mcp.tool(annotations=_annot("Submit raw transcoding job", _WRITE_OPEN))
async def start_encode2_raw(query: dict[str, Any], payload: str | None = None) -> dict[str, Any]:
    """Submit a job with the raw `query` JSON.

    The `query` dict can be either the wrapped form `{"query": {...inner...}}`
    or the inner object directly — the underlying client auto-wraps if needed.

    The inner query MUST have shape:
        {
            "source": "<url>",
            "encoder_version": 2,
            "format": [                 # ARRAY of output specs
                {
                    "output": "mp4",    # STRING type field. NOT "format".
                    ...                 # encoding params per the recipe
                }
            ]
        }

    Common composition mistakes this tool catches up front:
    - `"format": "mp4"` inside an entry instead of `"output": "mp4"`.
    - Missing `output` field.
    - Unknown `output` value.
    - `format` as a string at the top level (must be an array).
    - `vmaf` without `distorted` (`source` = reference, `distorted` = encoded).
    - `video_intelligence` without `mode` (use `mode: "description"`, not
      `features`). Source must be https://; `description` modes need ≥10s
      clip, `search` ≥4s — check duration before submit (metadata job).

    Example vmaf query (encoder v1 — set explicitly here):
        {
            "source": "https://example.com/original.mp4",
            "encoder_version": 1,
            "format": [{
                "output": "vmaf",
                "distorted": "https://example.com/encoded.mp4",
                "destination": {"url": "s3://.../vmaf.json"}
            }]
        }

    Example video_intelligence query (encoder v2):
        {
            "source": "https://example.com/input.mp4",
            "encoder_version": 2,
            "format": [{
                "output": "video_intelligence",
                "mode": "description",
                "destination": {"url": "s3://.../vi/"}
            }]
        }

    Unlike `transcode_video`, this tool does **not** auto-inject
    `encoder_version`. Set `"encoder_version": 2` at the top of the inner
    query for all v2 outputs (`smart_thumbnail`, `ai_detection`,
    `video_intelligence`, `m4a`, …). Use `1` for VMAF and stitching per
    their recipes.

    For complex queries — ABR ladders, DRM, stitching, callbacks — call
    `search_qencode_docs(...)` then `fetch_qencode_doc(...)` to read the
    matching recipe before composing.
    """
    _require_scope("transcoding:write")
    # Normalize: accept wrapped or unwrapped form for validation, the API client
    # auto-wraps either way.
    inner = query.get("query") if isinstance(query.get("query"), dict) else query
    if not isinstance(inner, dict):
        raise ValueError(
            "`query` must be a JSON object — either the wrapped form "
            "`{\"query\": {...}}` or the inner transcoding params directly."
        )
    fmt = inner.get("format")
    if isinstance(fmt, str):
        raise ValueError(
            f"`format` at the top level of query is a STRING ({fmt!r}) — it "
            f"must be an ARRAY of output-spec objects. The string-type-of-output "
            f"field is named `output` and lives INSIDE each array entry: "
            f"`{{\"format\": [{{\"output\": \"{fmt}\", ...}}]}}`."
        )
    if fmt is None:
        raise ValueError(
            "`query.format` is required and must be an array of output-spec "
            "objects, e.g. `[{\"output\": \"mp4\", \"video_codec\": "
            "\"libx264\", ...}]`."
        )
    if not isinstance(fmt, list):
        raise ValueError(
            f"`query.format` must be an array of output-spec objects, got "
            f"{type(fmt).__name__}."
        )
    _validate_source(inner.get("source"))
    _validate_outputs_shape(fmt)

    user_sub, project_id = await _user_context()
    session_token = await derive_session_token(user_sub, project_id)
    client = _get_client()
    task = await client.create_task(session_token)
    started = await client.start_encode2(session_token, task["task_token"], query, payload=payload)
    return sanitize_qencode_payload(
        {
            "task_token": task["task_token"],
            "status_url": started.get("status_url"),
            "upload_url": task.get("upload_url"),
        }
    )


@mcp.tool(annotations=_annot("Search Qencode docs", _READ_LOCAL))
async def search_qencode_docs(query: str, limit: int = 8) -> dict[str, Any]:
    """Search the Qencode knowledge base (recipes + reference docs).

    Returns a ranked list of MCP resource URIs that match the query, each with
    a short summary. Call this first whenever you're unsure which recipe
    applies.

    To read the full content of any URI returned here, call
    `fetch_qencode_doc(uri)` next. (Some MCP clients also expose these URIs
    via `resources/read`, but `fetch_qencode_doc` works in every client.)

    Args:
        query: free-text search — output type, codec, DRM provider, feature name,
            etc. (e.g. "hls widevine ezdrm", "thumbnail sprite", "stitching",
            "speech to text translation")
        limit: max number of hits to return. Default 8.

    Returns:
        A dict with `hits`, each containing `uri`, `title`, `summary`, `score`.
        Pass `uri` to `fetch_qencode_doc` to read the full markdown.
    """
    hits = docs_module.search(query, limit=limit)
    return {
        "query": query,
        "hits": [
            {
                "uri": h.uri,
                "title": h.title,
                "summary": h.summary,
                "score": h.score,
            }
            for h in hits
        ],
    }


@mcp.tool(annotations=_annot("Read Qencode doc", _READ_LOCAL))
async def fetch_qencode_doc(uri: str) -> dict[str, Any]:
    """Read the full content of a Qencode knowledge-base resource by URI.

    Works for every URI returned by `search_qencode_docs` — recipes, best
    practices, storage, gotchas, error codes, and the schema digest. This
    is the tool-based counterpart to the MCP `resources/read` operation,
    provided because some MCP clients (notably Claude Desktop) don't expose
    `resources/read` to the model directly.

    Args:
        uri: a `qencode://...` URI from a `search_qencode_docs` hit.
            Examples:
              - qencode://recipe/hls_abr
              - qencode://docs/best-practices
              - qencode://docs/storage
              - qencode://docs/error-codes
              - qencode://schema/digest

    Returns:
        A dict with `uri`, `mime_type`, and `content` (the full markdown or
        JSON, depending on the doc). On unknown URI, returns
        `{"error": "...", "available_uris": [...]}` listing the URIs you can
        try instead.
    """
    if uri not in docs_module.RESOURCES:
        return {
            "error": f"Unknown URI: {uri!r}",
            "available_uris": sorted(docs_module.RESOURCES.keys()),
        }
    entry = docs_module.RESOURCES[uri]
    mime = "application/json" if entry.path.suffix == ".json" else "text/markdown"
    return {
        "uri": uri,
        "mime_type": mime,
        "title": entry.title,
        "content": entry.read(),
    }


# =============================================================================
# Media Storage tools (QCD-4422)
# -----------------------------------------------------------------------------
# These proxy to the portal's `derive-storage-access` endpoint (see
# docs/oauth-spec.md §6 + the endpoint contract). Per the portal decision they
# ride on the existing MCP grant — a verified RS JWT + active user + project
# membership — and are deliberately NOT gated on any OAuth scope (adding a
# `storage:*` scope would force already-authorized users to re-consent). So,
# unlike the transcoding tools, they call `_user_context()` but never
# `_require_scope(...)`.
# =============================================================================


def _clamp_expires(expires: int) -> int:
    """Clamp a presigned-URL TTL into the portal's accepted [300, 600] window."""
    return max(_STORAGE_EXPIRES_MIN, min(int(expires), _STORAGE_EXPIRES_MAX))


@mcp.tool(annotations=_annot("List storage buckets", _READ_OPEN))
async def list_buckets() -> dict[str, Any]:
    """List the Qencode Media Storage buckets available to the account.

    Returns a `buckets` array; each entry has `name`, `region`
    (us-west / eu-central), `created_at`, and `public`: true when the bucket is
    served over an unauthenticated CDN endpoint (readable without a signed URL).
    `public` is read-only here — bucket visibility is managed in the Qencode
    portal, not via these tools.

    Caveat: for a *just-created* bucket the `public` flag is not yet stable — it
    starts `false` and flips to `true` within a few seconds up to ~a minute as
    the CDN endpoint provisions. Don't cache a `public` value read right after
    `create_bucket`; poll until it settles (see qencode://docs/storage).

    Buckets are account-level (shared across the account's projects), not
    per-project.
    """
    user_sub, project_id = await _user_context()
    body = await derive_storage_access(user_sub, project_id, "list_buckets")
    return sanitize_qencode_payload({"buckets": body.get("buckets", [])})


@mcp.tool(annotations=_annot("Create storage bucket", _WRITE_OPEN))
async def create_bucket(name: str, region: str) -> dict[str, Any]:
    """Create a new Qencode Media Storage bucket.

    Call this ONLY on an explicit request to create a bucket or to keep a
    result long-term. Do NOT call it just because a transcoding request lacks a
    `destination`, or because the user says they have no bucket / nowhere to
    save the output — that is the default temp-storage case: omit `destination`
    (24-hour temp storage) and disclose it, do not provision an account-level
    bucket the user did not ask for.

    Args:
        name: 6–63 chars, lowercase letters / digits / hyphens
            (`^[a-z0-9][a-z0-9-]{4,61}[a-z0-9]$`) — no underscores or uppercase.
            A name that breaks this pattern is rejected (`invalid_bucket_name`).
        region: one of us-west, eu-central.

    Returns `{bucket, region, status}`:
      - `status: "created"` — a new bucket was provisioned.
      - `status: "exists"` — you already own a bucket with this name (no-op).
    A name already taken by another account fails with `bucket_conflict`.

    The bucket's CDN endpoint is provisioned asynchronously, so a new bucket is
    usually usable within a few seconds but may not appear in `list_buckets`
    immediately — poll `list_buckets` if you need to confirm it before using it.
    During that same async window the bucket reports `public: false` and then
    flips to `public: true` within a few seconds up to ~a minute as CDN
    provisioning completes; the `public` value read right after creation is not
    stable (see qencode://docs/storage).

    This tool does not make the bucket public; visibility is otherwise managed in
    the Qencode portal.
    """
    if region not in _STORAGE_REGIONS:
        raise ValueError(
            f"`region` must be one of {_STORAGE_REGIONS} (got {region!r})."
        )
    user_sub, project_id = await _user_context()
    body = await derive_storage_access(
        user_sub, project_id, "create_bucket", name=name, region=region
    )
    return sanitize_qencode_payload(
        {
            "bucket": body.get("bucket"),
            "region": body.get("region"),
            "status": body.get("status"),
        }
    )


@mcp.tool(annotations=_annot("List bucket objects", _READ_OPEN))
async def list_objects(
    bucket: str,
    prefix: str | None = None,
    continuation_token: str | None = None,
) -> dict[str, Any]:
    """Browse the contents of a Qencode Media Storage bucket.

    Args:
        bucket: bucket name (see `list_buckets`). An unknown bucket fails with
            `bucket_not_found`.
        prefix: optional key prefix to filter by (e.g. `raw/`).
        continuation_token: pass the `next_token` from a previous truncated
            response to fetch the next page.

    Returns `{objects: [{key, size, last_modified}], is_truncated}` plus
    `next_token` when `is_truncated` is true. One call returns up to ~1000
    objects; if the bucket (or prefix) holds more, `is_truncated` is true and
    you page by re-calling with `continuation_token=next_token`.
    """
    params: dict[str, Any] = {"bucket": bucket}
    if prefix:
        params["prefix"] = prefix
    if continuation_token:
        params["continuation_token"] = continuation_token
    user_sub, project_id = await _user_context()
    body = await derive_storage_access(user_sub, project_id, "list_objects", **params)
    result: dict[str, Any] = {
        "objects": body.get("objects", []),
        "is_truncated": bool(body.get("is_truncated", False)),
    }
    if body.get("next_token"):
        result["next_token"] = body["next_token"]
    return sanitize_qencode_payload(result)


@mcp.tool(annotations=_annot("Get object download URL", _READ_OPEN))
async def get_download_url(bucket: str, key: str, expires: int = 600) -> dict[str, Any]:
    """Return a time-limited download URL for an existing object.

    Args:
        bucket: bucket name. An unknown bucket fails with `bucket_not_found`.
        key: full object key (e.g. `out/result.mp4`).
        expires: presigned-URL lifetime in seconds, clamped to [300, 600].
            Values outside the range are silently clamped, not rejected.

    Returns `{url, method: "GET", expires_at}`. The `url` is always a presigned
    GET URL that stops working at `expires_at` (a timestamp within the clamped
    [300, 600] s window) — this holds for every bucket, regardless of its
    `public` flag. It is not a permanent link; if the user needs a lasting URL,
    re-issue this call when it expires. Hand `url` to the user verbatim — it
    carries the signature; do not edit it.
    """
    user_sub, project_id = await _user_context()
    body = await derive_storage_access(
        user_sub,
        project_id,
        "get_object",
        bucket=bucket,
        key=key,
        expires=_clamp_expires(expires),
    )
    # The `url` is the whole point of this tool and is a machine value with no
    # free-text injection surface. It may carry a presigned signature or a CDN
    # `?auth=<JWT>` token — do NOT route it through the secret redactor (that
    # would mangle the signature/JWT and make the URL unusable).
    return {
        "url": body.get("url"),
        "method": body.get("method", "GET"),
        "expires_at": body.get("expires_at"),
    }


@mcp.tool(annotations=_annot("Fetch URL into bucket", _WRITE_OPEN))
async def download_url_to_bucket(source_url: str, bucket: str, key: str) -> dict[str, Any]:
    """Server-side copy of a public URL into a bucket (no transcoding).

    The server fetches `source_url` itself and streams the bytes straight into
    the bucket via a short-lived presigned upload — use this to ingest an
    existing asset into Qencode Media Storage as-is. To store a *transcoded*
    result instead, set a `destination` on a transcoding job.

    IMPORTANT — this call is synchronous and blocking: it returns only after the
    whole file has been fetched and uploaded, and there is no job token or
    progress to poll (unlike transcoding). The transfer must finish inside the
    presigned upload window (~10 minutes) and is size-capped server-side, so it
    suits small/medium assets; very large or slow sources may time out — upload
    those out-of-band instead.

    Args:
        source_url: a publicly reachable `http(s)` URL the server can fetch
            directly. Non-http(s) schemes and private/loopback hosts are
            rejected up front; a source that responds with a redirect or a
            4xx/5xx fails the transfer.
        bucket: destination bucket name.
        key: destination object key (e.g. `raw/input.mov`). An existing object
            at this key is overwritten.

    Returns `{bucket, key, size_bytes, status: "uploaded"}`.
    """
    if not isinstance(source_url, str) or not source_url.startswith(("http://", "https://")):
        raise ValueError(
            "`source_url` must be an http(s) URL the server can fetch directly."
        )
    assert_safe_source_url(source_url)
    user_sub, project_id = await _user_context()
    presign = await derive_storage_access(
        user_sub,
        project_id,
        "put_object",
        bucket=bucket,
        key=key,
        expires=_STORAGE_EXPIRES_MAX,
    )
    put_url = presign.get("url")
    if not isinstance(put_url, str) or not put_url:
        raise RuntimeError("portal did not return a presigned upload URL.")
    assert_safe_storage_endpoint(put_url)
    size_bytes = await stream_source_to_presigned_put(source_url, put_url)
    return {"bucket": bucket, "key": key, "size_bytes": size_bytes, "status": "uploaded"}


harden_registered_tool_schemas(mcp)

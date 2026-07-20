"""Explicit MCP tool output JSON Schemas (discovery + structuredContent validation).

Auto-inferred ``dict[str, Any]`` outputs become empty closed objects when hardened;
these schemas match what each handler actually returns.
"""

from __future__ import annotations

from typing import Any

# Shared fragments
_HIT = {
    "type": "object",
    "properties": {
        "uri": {"type": "string"},
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "score": {"type": "number"},
    },
    "required": ["uri", "title", "summary", "score"],
    "additionalProperties": False,
}

# Mirrors tests/integration/contract/schemas/tool_get_job_status.json.
# Kept open (``additionalProperties: True``) because Qencode's /v1/status is a
# passthrough whose shape evolves over time — the contract test enumerates the
# known optional fields below, and any future addition (warnings keys, image
# variants, …) flows through without breaking structuredContent validation.
# ``schema_strict.forbid_additional_properties`` respects the explicit ``True``.
#
# Numeric-MEANING fields (``percent``, ``duration``, ``source_size``) accept
# both numbers and strings. Captured from the live QA API for a completed job
# (task 5d7f7203…), the upstream ``/v1/status`` serialises numeric values
# inconsistently:
#
#   percent      -> JSON number  (100)
#   duration     -> JSON string  ("5.759")
#   source_size  -> JSON string  ("2.71626")
#   api_version  -> JSON string  ("v1")
#   status_url   -> JSON string
#
# The fields that genuinely arrive as numeric-looking STRINGS are ``duration``
# and ``source_size``; ``percent`` is numeric on the terminal edge. We keep
# ``percent`` tolerant of a string anyway because the official schema digest
# (``src/qencode_mcp/docs/schema-digest.md``) documents the per-subtask
# ``percent`` as ``string`` and an in-flight top-level value may follow suit —
# a wider type is free insurance and cannot cause a false rejection.
#
# Note that ``duration``, ``source_size``, ``api_version`` and ``status_url``
# are NOT documented at top level in the schema digest at all but are present
# on the wire — which is why the original closed ``additionalProperties: false``
# schema rejected every completed-job response. The unit-test fake
# (``tests/unit/_fakes/qencode.py``) mirrors the captured shape and the
# regression test in ``tests/unit/test_get_job_status.py`` pins it.
#
# Upstream ``/v1/status`` often returns JSON ``null`` for output arrays while a
# job is in flight. ``get_job_status`` / ``wait_for_job`` normalise those to
# ``[]`` before returning so output-schema validation stays strict.
_STATUS_OBJECT = {
    "type": "object",
    "properties": {
        "status": {"type": "string"},
        "percent": {"type": ["integer", "number", "string", "null"]},
        "error": {"type": "integer"},
        "error_description": {"type": ["string", "null"]},
        "status_url": {"type": ["string", "null"]},
        "videos": {"type": "array"},
        "images": {"type": "array"},
        "audios": {"type": "array"},
        "texts": {"type": "array"},
        "warnings": {"type": "array"},
        "duration": {"type": ["number", "integer", "string", "null"]},
        "source_size": {"type": ["integer", "number", "string", "null"]},
        "api_version": {"type": ["string", "integer", "number"]},
    },
    "additionalProperties": True,
}

TOOL_OUTPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "transcode_video": {
        "type": "object",
        "properties": {
            "task_token": {"type": "string"},
            "status_url": {"type": ["string", "null"]},
            "upload_url": {"type": ["string", "null"]},
        },
        "required": ["task_token"],
        "additionalProperties": False,
    },
    "start_encode2_raw": {
        "type": "object",
        "properties": {
            "task_token": {"type": "string"},
            "status_url": {"type": ["string", "null"]},
            "upload_url": {"type": ["string", "null"]},
        },
        "required": ["task_token"],
        "additionalProperties": False,
    },
    "get_job_status": _STATUS_OBJECT,
    "get_job_status_detailed": _STATUS_OBJECT,
    "wait_for_job": _STATUS_OBJECT,
    "search_qencode_docs": {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "hits": {"type": "array", "items": _HIT},
        },
        "required": ["query", "hits"],
        "additionalProperties": False,
    },
    "fetch_qencode_doc": {
        "type": "object",
        "properties": {
            "uri": {"type": "string"},
            "mime_type": {"type": "string"},
            "title": {"type": "string"},
            "content": {"type": "string"},
            "error": {"type": "string"},
            "available_uris": {"type": "array", "items": {"type": "string"}},
        },
        "additionalProperties": False,
    },
    # Media Storage tools (QCD-4422). Shapes mirror the derive-storage-access
    # endpoint contract §4; the RS re-projects the portal body into these.
    "list_buckets": {
        "type": "object",
        "properties": {
            "buckets": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "region": {"type": "string"},
                        "created_at": {"type": "string"},
                        "public": {"type": "boolean"},
                    },
                    "required": ["name", "region", "created_at", "public"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["buckets"],
        "additionalProperties": False,
    },
    "create_bucket": {
        "type": "object",
        "properties": {
            "bucket": {"type": "string"},
            "region": {"type": "string"},
            "status": {"type": "string"},
        },
        "required": ["bucket", "region", "status"],
        "additionalProperties": False,
    },
    "list_objects": {
        "type": "object",
        "properties": {
            "objects": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string"},
                        "size": {"type": "integer"},
                        "last_modified": {"type": "string"},
                    },
                    "required": ["key", "size", "last_modified"],
                    "additionalProperties": False,
                },
            },
            "is_truncated": {"type": "boolean"},
            "next_token": {"type": "string"},
        },
        "required": ["objects", "is_truncated"],
        "additionalProperties": False,
    },
    "get_download_url": {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "method": {"type": "string"},
            "expires_at": {"type": ["string", "null"]},
        },
        "required": ["url", "method"],
        "additionalProperties": False,
    },
    "download_url_to_bucket": {
        "type": "object",
        "properties": {
            "bucket": {"type": "string"},
            "key": {"type": "string"},
            "size_bytes": {"type": "integer"},
            "status": {"type": "string"},
        },
        "required": ["bucket", "key", "size_bytes", "status"],
        "additionalProperties": False,
    },
}

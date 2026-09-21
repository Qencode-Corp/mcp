"""Safe, per-tool argument descriptors for usage analytics (QCD-4520).

The hard privacy rule (QCD-4520 "Safe arg descriptors only"): we NEVER store
raw arguments. No source URLs, no ``task_token``/session tokens, no
``destination`` URLs, no full ``query`` objects. We extract only coarse,
non-identifying shape facts about a submission:

* ``output_formats``  — the distinct output *types* requested (e.g.
  ``["mp4", "thumbnails"]``), order-preserving and de-duplicated so an
  N-rung ladder does not become ``["mp4", "mp4", "mp4"]``.
* ``rendition_count`` — total renditions across the request (ABR
  ``stream[]`` entries counted individually; a plain output entry counts 1).
* ``encoder_version`` — the effective encoder version (read from the raw
  query, or derived the same way ``transcode_video`` derives its default).
* ``source_scheme``   — the URL *scheme only* (``https`` / ``http`` / ``s3``
  / ``tus``), never the URL itself.
* ``has_destination`` — 1 if any output/stream/format carries a
  ``destination``, else 0. The presence flag, not the value.

Only ``transcode_video`` and ``start_encode2_raw`` carry a submission shape;
every other tool (status polls, docs lookups) returns the empty descriptor.
The docs-tool descriptors the spec mentions (query length / doc slug) are
deferred for the MVP — there are no columns for them in ``tool_usage``
(see the step-1 deviation notes).

Everything here is wrapped so a malformed or hostile argument shape can only
ever yield the empty descriptor — instrumentation must never raise.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

# Local copies (intentionally NOT imported from server.tools): importing that
# module triggers tool registration + the FastMCP app build, which we must not
# pull into this leaf module. The duplication is a handful of literals.
_KNOWN_SCHEMES: tuple[tuple[str, str], ...] = (
    ("https://", "https"),
    ("http://", "http"),
    ("s3://", "s3"),
    ("tus:", "tus"),
)
_ENCODER_VERSION_1_OUTPUTS = frozenset({"vmaf"})

# Tools whose arguments describe a transcoding submission.
_SUBMISSION_TOOLS = frozenset({"transcode_video", "start_encode2_raw"})


@dataclass(frozen=True, slots=True)
class SafeArgDescriptors:
    """The subset of :class:`~qencode_mcp.usage.events.UsageEvent` fields that
    come from a tool's arguments. Empty for non-submission tools."""

    output_formats: list[str] = field(default_factory=list)
    rendition_count: int = 0
    encoder_version: int = 0
    source_scheme: str = ""
    has_destination: int = 0


def hash_arguments(arguments: dict[str, Any] | None) -> str:
    """Return a stable SHA-256 hex digest of the tool arguments (QCD-4529).

    Used for silent-retry dedup and loop detection: an identical hash within a
    short window is a retry, a different hash is a new request. Serialised with
    ``sort_keys`` so key order does not perturb the digest, and ``default=str``
    so an exotic value can never make hashing raise. This is a one-way digest of
    the *whole* argument object — the raw args themselves are never stored. On
    any failure returns ``""`` (instrumentation must never raise).
    """
    if not arguments:
        return ""
    try:
        canonical = json.dumps(
            arguments, sort_keys=True, separators=(",", ":"), default=str
        )
        return hashlib.sha256(canonical.encode()).hexdigest()
    except Exception:
        return ""


def extract_descriptors(tool_name: str, arguments: dict[str, Any] | None) -> SafeArgDescriptors:
    """Return the safe descriptors for a tool call, or empty on anything odd."""
    if tool_name not in _SUBMISSION_TOOLS or not isinstance(arguments, dict):
        return SafeArgDescriptors()
    try:
        source, outputs, explicit_ev = _submission_shape(tool_name, arguments)
        return SafeArgDescriptors(
            output_formats=_output_formats(outputs),
            rendition_count=_rendition_count(outputs),
            encoder_version=_encoder_version(outputs, explicit_ev),
            source_scheme=_scheme(source),
            has_destination=_has_destination(outputs),
        )
    except Exception:
        # Defensive: a weird arg shape must never break instrumentation.
        return SafeArgDescriptors()


def _submission_shape(
    tool_name: str, arguments: dict[str, Any]
) -> tuple[Any, list[Any], int | None]:
    """Normalise both submission tools to ``(source, outputs, encoder_version?)``."""
    if tool_name == "transcode_video":
        # encoder_version is auto-injected downstream, not an argument here.
        return arguments.get("source"), _as_list(arguments.get("outputs")), None
    # start_encode2_raw: accept wrapped {"query": {...}} or the inner object.
    query = arguments.get("query")
    inner = query.get("query") if isinstance(query, dict) and isinstance(
        query.get("query"), dict
    ) else query
    if not isinstance(inner, dict):
        return None, [], None
    ev = inner.get("encoder_version")
    return inner.get("source"), _as_list(inner.get("format")), ev if isinstance(ev, int) else None


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _output_types(outputs: list[Any]) -> list[str]:
    """Every entry's ``output`` string, in order (with duplicates)."""
    return [
        e["output"]
        for e in outputs
        if isinstance(e, dict) and isinstance(e.get("output"), str)
    ]


def _output_formats(outputs: list[Any]) -> list[str]:
    """Distinct output types, order-preserving."""
    seen: dict[str, None] = {}
    for t in _output_types(outputs):
        seen.setdefault(t, None)
    return list(seen)


def _rendition_count(outputs: list[Any]) -> int:
    """Total renditions: ABR ``stream[]`` entries counted individually."""
    total = 0
    for entry in outputs:
        if not isinstance(entry, dict):
            continue
        stream = entry.get("stream")
        total += len(stream) if isinstance(stream, list) and stream else 1
    return total


def _encoder_version(outputs: list[Any], explicit: int | None) -> int:
    """Effective encoder version: explicit value wins; else derive the default."""
    if explicit is not None:
        return explicit
    if not outputs:
        return 0
    types = set(_output_types(outputs))
    return 1 if types & _ENCODER_VERSION_1_OUTPUTS else 2


def _scheme(source: Any) -> str:
    if not isinstance(source, str):
        return ""
    for prefix, name in _KNOWN_SCHEMES:
        if source.startswith(prefix):
            return name
    return ""


def _has_destination(outputs: list[Any]) -> int:
    for entry in outputs:
        if not isinstance(entry, dict):
            continue
        if entry.get("destination"):
            return 1
        stream = entry.get("stream")
        if isinstance(stream, list):
            for s in stream:
                if isinstance(s, dict) and s.get("destination"):
                    return 1
    return 0

"""The usage-analytics row model and exception classification (QCD-4520).

This module is pure and dependency-light on purpose: it holds the immutable
:class:`UsageEvent` (one row per tool invocation), the mapping from a raised
exception to an ``(outcome, error_category, qencode_error, error_detail)``
tuple, and the salted one-way hash of the sensitive token ``sub``. Nothing here
does I/O.

Why classification lives here (and why it is type-based)
--------------------------------------------------------
The spec asks for ``outcome ∈ {ok, tool_error, exception}`` and an
``error_category``. Two realities shape the implementation:

1. **The MCP ``isError`` flag is not observable at our instrumentation
   point.** MCPServer's ``Tool.run`` catches every tool exception and
   re-raises it as ``ToolError`` / ``UnexpectedToolError`` from the
   original *below* the ``MCPServer.call_tool`` hook we patch; the
   ``isError`` result is then built even further down in the low-level
   ``Server``. So we cannot read the boolean — we reconstruct the
   outcome ourselves from the ORIGINAL exception (available on
   ``ToolError.__cause__``).

2. **``errors.py`` only carries Qencode API codes.** Our validation
   (``ValueError``), scope/auth/bridge (``RuntimeError``) failures have no
   numeric code. So ``error_category`` is our own small, reviewable taxonomy,
   not a 1:1 map of ``errors.py``.

The distinction we care about operationally: an *expected/handled* failure
that the tool surfaces to the model (``tool_error``) vs. an *unexpected*
crash worth alerting on (``exception``). All the failure modes the tools
raise deliberately (validation, SSRF reject, scope, missing auth context,
bridge/portal failure, upstream API error) are ``tool_error``; anything else
(``KeyError``, ``TypeError``, …) is ``exception``.

Step 7 of the rollout may replace the ``RuntimeError`` message heuristics
below with dedicated marker exception subclasses in ``server/tools.py`` — the
public surface of this module (``classify_exception``) stays the same.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from ..errors import (
    AuthContextError,
    BridgeError,
    LivestreamError,
    QencodeAPIError,
    ScopeError,
    StorageError,
    ValidationError,
)


class Outcome(str, Enum):
    """How a tool invocation ended, from the analytics point of view."""

    OK = "ok"
    TOOL_ERROR = "tool_error"
    EXCEPTION = "exception"
    # Bearer refused at the door. Not a tool failure and not a success, so
    # error-rate queries that list tool_error and exception leave it out.
    REFUSED = "refused"


class ErrorCategory(str, Enum):
    """Coarse, actionable bucket for a failed invocation.

    Deliberately small and LowCardinality-friendly. ``NONE`` is the empty
    string so a successful row leaves the column blank rather than carrying a
    sentinel word.
    """

    NONE = ""
    VALIDATION = "validation"  # ValueError from arg/shape/SSRF checks
    SCOPE = "scope"  # OAuth scope missing (_require_scope)
    AUTH = "auth"  # missing/incomplete authenticated user context
    BRIDGE = "bridge"  # portal derive-session-token failure
    STORAGE = "storage"  # Media Storage portal op returned a non-200 (StorageError)
    LIVE = "live"  # live-streaming portal op returned a non-200 (LivestreamError)
    QENCODE_API = "qencode_api"  # non-zero code from the Qencode API
    UNEXPECTED = "unexpected"  # anything not deliberately raised → a bug


def _unwrap(exc: BaseException) -> BaseException:
    """Return the original tool exception behind FastMCP's ``ToolError`` wrap."""
    if isinstance(exc, ToolError) and exc.__cause__ is not None:
        return exc.__cause__
    return exc


def classify_exception(
    exc: BaseException | None,
) -> tuple[Outcome, ErrorCategory, int, str]:
    """Map a raised exception (or ``None``) to ``(outcome, category, code, detail)``.

    ``code`` is the Qencode API error number when the cause is a
    :class:`QencodeAPIError`, else ``0``. ``detail`` is a fine-grained,
    low-cardinality sub-label under ``category`` (QCD-4529): the ``detail``
    carried by a :class:`ValidationError` (e.g. ``source_scheme``,
    ``format_output_inversion``), else the empty string.
    """
    if exc is None:
        return Outcome.OK, ErrorCategory.NONE, 0, ""

    original = _unwrap(exc)

    if isinstance(original, QencodeAPIError):
        return Outcome.TOOL_ERROR, ErrorCategory.QENCODE_API, int(original.code), ""

    # Typed tool-boundary errors (preferred: robust, not message-dependent).
    if isinstance(original, ScopeError):
        return Outcome.TOOL_ERROR, ErrorCategory.SCOPE, 0, ""
    if isinstance(original, BridgeError):
        return Outcome.TOOL_ERROR, ErrorCategory.BRIDGE, 0, ""
    if isinstance(original, StorageError):
        # Handled Media Storage failure; the portal code (e.g. bucket_not_found)
        # is the low-cardinality error_detail.
        return Outcome.TOOL_ERROR, ErrorCategory.STORAGE, 0, original.code
    if isinstance(original, LivestreamError):
        return Outcome.TOOL_ERROR, ErrorCategory.LIVE, 0, original.code
    if isinstance(original, AuthContextError):
        return Outcome.TOOL_ERROR, ErrorCategory.AUTH, 0, ""

    if isinstance(original, ValidationError):
        # Typed validation error carries the precise sub-label.
        return Outcome.TOOL_ERROR, ErrorCategory.VALIDATION, 0, original.detail
    if isinstance(original, ValueError):
        # Plain ValueError (e.g. an un-labelled SSRF reject) — validation, no detail.
        return Outcome.TOOL_ERROR, ErrorCategory.VALIDATION, 0, ""

    if isinstance(original, RuntimeError):
        # Fallback for any plain RuntimeError that predates / bypasses the
        # typed classes above. Stable, non-user-controlled message prefixes
        # from tools.py / bridge.py.
        msg = str(original)
        if "scope" in msg:
            return Outcome.TOOL_ERROR, ErrorCategory.SCOPE, 0, ""
        if "derive-session-token" in msg:
            return Outcome.TOOL_ERROR, ErrorCategory.BRIDGE, 0, ""
        if "authenticated user context" in msg or "required claims" in msg:
            return Outcome.TOOL_ERROR, ErrorCategory.AUTH, 0, ""
        # An unclassified RuntimeError is more likely a genuine bug than a
        # handled path — surface it as an exception so it shows up in alerts.
        return Outcome.EXCEPTION, ErrorCategory.UNEXPECTED, 0, ""

    return Outcome.EXCEPTION, ErrorCategory.UNEXPECTED, 0, ""


def hash_user_sub(value: str | None, salt: str | None) -> str:
    """Return a salted SHA-256 hex digest of ``value``, or ``""`` when we can't.

    Used for ``session_hash`` — on the stateless transport a digest of the
    caller's access-token identity, formerly the ``mcp-session-id`` header
    (see ``usage/instrument.py``). Enough to group events by connection
    episode, impossible to reverse without the salt. When either the salt or
    the value is missing we store no identifier at all (empty string) rather
    than a weak unsalted hash.
    """
    if not value or not salt:
        return ""
    return hashlib.sha256(f"{salt}{value}".encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class UsageEvent:
    """One analytics row per tool invocation. Mirrors the ClickHouse DDL.

    Field order/names track the ``tool_usage`` table column for column. All
    fields have safe defaults so a partially-populated event (e.g. an
    unauthenticated call that failed before we read claims) still serialises.
    """

    tool_name: str
    tool_kind: str = ""
    environment: str = ""
    instance_id: str = ""
    project_id: str = ""
    # Raw ``sub`` from the validated JWT. Stored verbatim (QCD-4520 update):
    # replaces the earlier salted ``user_sub_hash`` and the ``account_id`` column.
    user_sub: str = ""
    scope_required: str = ""
    outcome: str = Outcome.OK.value
    error_category: str = ErrorCategory.NONE.value
    # Fine-grained sub-label under error_category (QCD-4529); "" on success or
    # when no precise label applies. On an ``ok`` row it labels an agent
    # mistake the tool returned as a normal result (QCD-5238).
    error_detail: str = ""
    qencode_error: int = 0
    duration_ms: int = 0
    # Size of the serialised tool response, for oversized-payload monitoring (QCD-4529).
    response_bytes: int = 0
    # Safe arg descriptors (see usage/descriptors.py) — never raw args.
    output_formats: list[str] = field(default_factory=list)
    rendition_count: int = 0
    encoder_version: int = 0
    source_scheme: str = ""
    has_destination: int = 0
    # SHA-256 of the (normalised) tool arguments — silent-retry dedup / loop
    # detection. Never the raw args (QCD-4529).
    args_hash: str = ""
    # The job token, so a submit can be joined to its later job outcome
    # (QCD-4529). Non-secret identifier; from the result or a status arg.
    task_token: str = ""
    # MCP client info (best-effort; empty when unavailable). ``client_name`` and
    # ``client_version`` are ALWAYS empty on the stateless transport — they live
    # only inside the ``initialize`` message, which the server no longer
    # retains. Columns kept so the schema survives a revert to stateful;
    # attribute clients via ``user_agent_raw`` instead.
    client_name: str = ""
    client_version: str = ""
    # Repeated by the client in the ``MCP-Protocol-Version`` header on every
    # post-handshake request, so this one survives statelessness.
    protocol_version: str = ""
    # Raw HTTP User-Agent — the only client attribution on a stateless
    # transport (QCD-4529).
    user_agent_raw: str = ""
    # Per-access-token identifier (~1 h) standing in for the transport session
    # id the stateless transport no longer issues. See usage/instrument.py.
    session_hash: str = ""
    # Debug blobs: full MCP args / result JSON (URLs kept; credential
    # field values redacted). See usage/payloads.py for caps + scrubbing.
    args_json: str = ""
    result_json: str = ""
    error_message: str = ""
    # Generated last so callers never have to pass them.
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    event_time: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_json_row(self) -> dict[str, Any]:
        """Serialise for ClickHouse ``JSONEachRow`` insertion.

        ``event_time`` becomes a millisecond-precision UTC string (matching
        ``DateTime64(3, 'UTC')``); everything else is already a JSON-native
        type. Booleans-as-``UInt8`` are stored as plain ints by construction.
        """
        row = asdict(self)
        row["event_time"] = self.event_time.astimezone(timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S.%f"
        )[:-3]
        return row

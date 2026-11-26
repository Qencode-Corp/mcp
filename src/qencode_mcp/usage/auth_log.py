"""One ``tool_usage`` row per refused Bearer on ``/mcp``.

A rejected request never reaches a tool, so the row uses the columns that
table already has. No new table and no new columns. Successful calls do not
write this row. The token itself is not stored: the reason goes in
``error_detail``. ``user_sub`` and ``project_id`` are filled only when the
signature already verified. The OAuth ``client_id`` is not the MCP client
name, so it goes in ``args_json`` (empty on a refusal) rather than
``client_name``.
"""

from __future__ import annotations

import json
from typing import Any

from ..auth import AuthFailure
from ..config import config
from ..secrets_filter import redact_known_secrets
from .events import ErrorCategory, Outcome, UsageEvent


def _header(scope: dict[str, Any], name: str) -> str:
    target = name.lower().encode()
    for key, value in scope.get("headers") or []:
        if key.lower() == target:
            try:
                return value.decode("latin-1")
            except Exception:
                return ""
    return ""


def _client_id_args(client_id: str) -> str:
    """OAuth client id in the existing debug column. Empty when we do not have one."""
    if not client_id:
        return ""
    return json.dumps({"client_id": redact_known_secrets(client_id)}, separators=(",", ":"))


def record_auth_rejection(scope: dict[str, Any], failure: AuthFailure) -> None:
    """Enqueue a refusal into ``tool_usage``. Never raises; no-op when tracking is off."""
    if not config.usage_tracking_active:
        return
    # Imported here so instrumentation can import ``auth`` without a cycle.
    from .instrument import get_emitter

    emitter = get_emitter()
    if emitter is None:
        return
    try:
        user_agent = _header(scope, "user-agent")
        project_id = failure.project_id or ""
        emitter.emit(
            UsageEvent(
                # No tool ran. The reason lives in error_detail, not in a new column.
                tool_name="",
                environment=config.ENVIRONMENT,
                instance_id=config.MCP_INSTANCE_ID,
                project_id=redact_known_secrets(project_id) if project_id else "",
                # Same bare id the tool rows store, so the two kinds of row join.
                user_sub=(failure.user_sub or "").removeprefix("user_"),
                scope_required=failure.scope_required,
                outcome=Outcome.REFUSED.value,
                error_category=ErrorCategory.AUTH.value,
                error_detail=failure.reason,
                protocol_version=_header(scope, "mcp-protocol-version"),
                user_agent_raw=redact_known_secrets(user_agent) if user_agent else "",
                args_json=_client_id_args(failure.client_id),
            )
        )
    except Exception:
        return

"""How L3 tests reach into the MCP tool layer.

Two implementations of the same shape:

* ``DirectCallContext`` — invokes the tool coroutine in-process, with a
  fake ``AccessTokenWithClaims`` pushed into the MCP auth context. Skips
  the HTTP transport and ``QencodeTokenVerifier`` entirely, but keeps the
  *real* bridge → portal-qa → Qencode QA path. This is what 22 of our 28
  L3 tests use today; no OAuth dependency.

* ``HTTPCallContext`` — invokes through the real MCP HTTP surface using a
  live OAuth access token. Pending the auth-qa service-account credential;
  3 transport-sanity tests are placeholder-skipped until it lands.

Tests are written against the small ``MCPCallContext`` protocol so when
``HTTPCallContext`` is enabled we don't rewrite existing tests — we just
add new ones that opt into the HTTP fixture.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Protocol

from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

from qencode_mcp import bridge
from qencode_mcp.auth import AccessTokenWithClaims
from qencode_mcp.server.tools import (
    create_bucket,
    download_url_to_bucket,
    fetch_job_result,
    fetch_qencode_doc,
    get_download_url,
    get_job_status,
    get_job_status_detailed,
    list_buckets,
    list_objects,
    search_qencode_docs,
    start_encode2_raw,
    transcode_video,
    wait_for_job,
)


class MCPCallContext(Protocol):
    """Common shape used by L3 tests, regardless of transport."""

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any: ...


_TOOLS = {
    "transcode_video": transcode_video,
    "start_encode2_raw": start_encode2_raw,
    "get_job_status": get_job_status,
    "get_job_status_detailed": get_job_status_detailed,
    "wait_for_job": wait_for_job,
    "search_qencode_docs": search_qencode_docs,
    "fetch_qencode_doc": fetch_qencode_doc,
    # QCD-4560: reads a completed job's result FILE from storage (not the API),
    # so it is the one tool whose live hop is the temp bucket / CDN.
    "fetch_job_result": fetch_job_result,
    # Media Storage tools (QCD-4422). No _require_scope; the bridge derives
    # storage access org-wide via PORTAL_STORAGE_DERIVE_URL.
    "list_buckets": list_buckets,
    "create_bucket": create_bucket,
    "list_objects": list_objects,
    "get_download_url": get_download_url,
    "download_url_to_bucket": download_url_to_bucket,
}

# Module-level append-only ledger of every job task_token created via the
# in-process call context during the current pytest session. Populated by
# ``DirectCallContext.call_tool`` whenever a handler returns a dict carrying
# a ``task_token`` field (i.e. transcode_video / start_encode2_raw). The
# conftest ``pytest_terminal_summary`` hook formats it for the operator so
# every Qencode artefact this run created is greppable in the portal UI
# without going back to the pytest log to read task_tokens out of -v output.
#
# Kept here (next to ``call_tool``) rather than in conftest because (a) the
# recorder lives where the sniff happens, and (b) future ``HTTPCallContext``
# can write to the same list without re-implementing the bookkeeping.
RECORDED_JOBS: list[dict[str, str]] = []
_TASK_TOKEN_RETURNING_TOOLS = frozenset({"transcode_video", "start_encode2_raw"})


class DirectCallContext:
    """Invoke tool handlers in-process with a fake user context.

    The fake ``AccessTokenWithClaims`` carries the *real* QA ``user_sub`` /
    ``project_id`` so the bridge can derive a real session_token from
    portal-qa for the same identity an end-user would use. We don't fake
    the bridge or the Qencode client — they go to the live services.
    """

    def __init__(
        self,
        user_sub: str,
        project_id: str,
        account_id: str = "",
        scopes: tuple[str, ...] = ("transcoding:read", "transcoding:write"),
    ) -> None:
        self._access_token = AccessTokenWithClaims(
            token="l3-direct",
            client_id="l3-direct",
            scopes=list(scopes),
            expires_at=None,
            resource=None,
            sub=user_sub,
            qencode_project_id=project_id,
            qencode_account_id=account_id,
        )

    @asynccontextmanager
    async def _authed(self) -> AsyncIterator[None]:
        user = AuthenticatedUser(self._access_token)
        token = auth_context_var.set(user)
        # Force the bridge to fetch a fresh session token: the previous test
        # may have cached one under the same key, and a stale cached entry
        # would mask a real portal regression.
        bridge._session_cache.clear()
        try:
            yield
        finally:
            auth_context_var.reset(token)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        try:
            handler = _TOOLS[name]
        except KeyError as e:
            raise KeyError(f"L3: unknown tool {name!r}") from e
        async with self._authed():
            result = await handler(**arguments)
        if (
            name in _TASK_TOKEN_RETURNING_TOOLS
            and isinstance(result, dict)
            and isinstance(result.get("task_token"), str)
        ):
            RECORDED_JOBS.append(
                {
                    "task_token": result["task_token"],
                    "tool": name,
                    "payload": str(arguments.get("payload", "")),
                }
            )
        return result

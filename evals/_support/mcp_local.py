"""Generate project-local MCP config for Claude CLI eval runs."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

EVALS_DIR = Path(__file__).resolve().parents[1]
DEFAULT_MCP_CONFIG_PATH = EVALS_DIR / ".mcp.local.json"
DEFAULT_SERVER_NAME = "qencode-local"

# Trace filter: only calls to these tools are recorded from the Claude CLI
# stream, so the scorers never see the CLI's own built-ins (Read, Bash, …).
# A tool missing here is INVISIBLE to every scorer — the model can call it and
# the case still fails on `tool_called` — so this set must list the full server
# surface. `tests/unit/test_l4_scripts.py` pins it against the tools/list
# snapshot; add new tools in both places.
QENCODE_TOOL_NAMES = frozenset(
    {
        "fetch_job_result",
        "fetch_qencode_doc",
        "get_job_status",
        "get_job_status_detailed",
        "list_jobs",
        "refresh_jobs",
        "transcode_video",
        "start_encode2_raw",
        "search_qencode_docs",
        "list_buckets",
        "create_bucket",
        "list_objects",
        "get_download_url",
        "download_url_to_bucket",
        "open_player",
        "list_live_projects",
        "get_live_project",
        "create_live_project",
        "list_live_streams",
        "get_live_stream",
        "create_live_stream",
        "update_live_stream",
        "delete_live_stream",
        "start_live_stream",
        "stop_live_stream",
        "get_live_stream_key",
        "add_playback_id",
        "remove_playback_id",
        "add_simulcast_target",
        "remove_simulcast_target",
        "get_live_stream_health",
    }
)


def mint_eval_bearer_token() -> str:
    """RS256 bearer accepted by the local fake stack (shared key across processes)."""
    from evals._support.eval_auth import configure_shared_eval_as, mint_shared_bearer_token

    stack_url = os.environ.get("MCP_RESOURCE_URL", "http://127.0.0.1:8080")
    configure_shared_eval_as(stack_url=stack_url)
    return mint_shared_bearer_token(
        resource_url=os.environ["MCP_RESOURCE_URL"],
        as_issuer=os.environ["AS_ISSUER"],
    )


def build_mcp_config(
    *,
    mcp_url: str,
    bearer_token: str,
    server_name: str = DEFAULT_SERVER_NAME,
    extra_headers: dict[str, str] | None = None,
    always_load: bool = True,
) -> dict[str, Any]:
    headers: dict[str, str] = {"Authorization": f"Bearer {bearer_token}"}
    if extra_headers:
        headers.update(extra_headers)
    server: dict[str, Any] = {
        "type": "http",
        "url": mcp_url.rstrip("/"),
        "headers": headers,
    }
    if always_load:
        server["alwaysLoad"] = True
    return {"mcpServers": {server_name: server}}


def write_mcp_config(
    config: dict[str, Any],
    path: Path = DEFAULT_MCP_CONFIG_PATH,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return path


def ensure_mcp_config(
    *,
    mcp_url: str,
    bearer_token: str,
    server_name: str = DEFAULT_SERVER_NAME,
    extra_headers: dict[str, str] | None = None,
    path: Path = DEFAULT_MCP_CONFIG_PATH,
) -> Path:
    """Write ``evals/.mcp.local.json`` for Claude CLI ``--mcp-config``."""
    config = build_mcp_config(
        mcp_url=mcp_url,
        bearer_token=bearer_token,
        server_name=server_name,
        extra_headers=extra_headers,
    )
    return write_mcp_config(config, path)


def ensure_local_mcp_config(
    *,
    stack_url: str,
    path: Path = DEFAULT_MCP_CONFIG_PATH,
    bearer_token: str | None = None,
) -> tuple[Path, str]:
    """Backward-compatible helper for local fake stack."""
    token = bearer_token or mint_eval_bearer_token()
    mcp_url = f"{stack_url.rstrip('/')}/mcp"
    config_path = ensure_mcp_config(
        mcp_url=mcp_url,
        bearer_token=token,
        server_name=DEFAULT_SERVER_NAME,
        extra_headers={"X-API-Key": "eval-local"},
        path=path,
    )
    return config_path, token

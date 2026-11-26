"""MCP facade: MCPServer application, tools and prompts.

The external contract of the `qencode_mcp.server` package is preserved 1:1 —
imports of `mcp`, `run`, and tool names work the same as before the split.
"""

from ..config import config

# Imported for side effects: the decorators register tools and prompts on `mcp`.
from . import livestream, prompts, tools  # noqa: F401, E402
from .app import (
    REVIEW_PLAYER_MINIMAL_CSP_NO_FRAME_WIDGET_URI,
    REVIEW_PLAYER_MINIMAL_CSP_OPENAI_FRAME_ONLY_WIDGET_URI,
    REVIEW_PLAYER_MINIMAL_CSP_REDIRECT_ONLY_WIDGET_URI,
    REVIEW_PLAYER_MINIMAL_CSP_UI_FRAME_ONLY_WIDGET_URI,
    REVIEW_PLAYER_MINIMAL_CSP_WIDGET_URI,
    REVIEW_PLAYER_MINIMAL_WIDGET_URI,
    mcp,
    run,
)


def _reregister_open_player(*, meta: dict | None) -> None:
    """Replace the decorated player tool while changing only its UI metadata."""
    player_tool = mcp._tool_manager.get_tool("open_player")
    mcp.remove_tool("open_player")
    mcp.add_tool(
        player_tool.fn,
        name=player_tool.name,
        title=player_tool.title,
        description=player_tool.description,
        annotations=player_tool.annotations,
        icons=player_tool.icons,
        meta=meta,
    )


# QA-only review profiles. app.py separately controls the corresponding
# ui:// resource so each profile changes only one part of the player surface.
if config.MCP_REVIEW_HIDE_PLAYER:
    mcp.remove_tool("open_player")
elif config.MCP_REVIEW_PLAYER_TOOL_ONLY:
    _reregister_open_player(meta=None)
elif (
    config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY
    or config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY
    or config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY
    or config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME
    or config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP
    or config.MCP_REVIEW_PLAYER_MINIMAL_UI
):
    if config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY:
        widget_uri = REVIEW_PLAYER_MINIMAL_CSP_UI_FRAME_ONLY_WIDGET_URI
    elif config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY:
        widget_uri = REVIEW_PLAYER_MINIMAL_CSP_OPENAI_FRAME_ONLY_WIDGET_URI
    elif config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY:
        widget_uri = REVIEW_PLAYER_MINIMAL_CSP_REDIRECT_ONLY_WIDGET_URI
    elif config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME:
        widget_uri = REVIEW_PLAYER_MINIMAL_CSP_NO_FRAME_WIDGET_URI
    elif config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP:
        widget_uri = REVIEW_PLAYER_MINIMAL_CSP_WIDGET_URI
    else:
        widget_uri = REVIEW_PLAYER_MINIMAL_WIDGET_URI
    _reregister_open_player(
        meta={
            "ui": {"resourceUri": widget_uri},
            "openai/outputTemplate": widget_uri,
        }
    )

# Re-export tools for compatibility with scripts and tests that do
# `from qencode_mcp.server import transcode_video` and similar.
from .livestream import (  # noqa: E402
    add_playback_id,
    add_simulcast_target,
    create_live_project,
    create_live_stream,
    delete_live_stream,
    get_live_project,
    get_live_stream,
    get_live_stream_health,
    get_live_stream_key,
    list_live_projects,
    list_live_streams,
    remove_playback_id,
    remove_simulcast_target,
    start_live_stream,
    stop_live_stream,
    update_live_stream,
)
from .tools import (  # noqa: E402
    create_bucket,
    download_url_to_bucket,
    fetch_job_result,
    fetch_qencode_doc,
    get_download_url,
    get_job_status,
    get_job_status_detailed,
    list_buckets,
    list_jobs,
    list_objects,
    refresh_jobs,
    search_qencode_docs,
    start_encode2_raw,
    transcode_video,
)

__all__ = [
    "mcp",
    "run",
    "transcode_video",
    "start_encode2_raw",
    "get_job_status",
    "get_job_status_detailed",
    "search_qencode_docs",
    "fetch_qencode_doc",
    "fetch_job_result",
    "list_jobs",
    "refresh_jobs",
    "list_buckets",
    "create_bucket",
    "list_objects",
    "get_download_url",
    "download_url_to_bucket",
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
]

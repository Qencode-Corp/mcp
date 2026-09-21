"""MCP facade: MCPServer application, tools and prompts.

The external contract of the `qencode_mcp.server` package is preserved 1:1 —
imports of `mcp`, `run`, and tool names work the same as before the split.
"""

# Imported for side effects: the decorators register tools and prompts on `mcp`.
from . import prompts, tools  # noqa: F401, E402
from .app import mcp, run

# Re-export tools for compatibility with scripts and tests that do
# `from qencode_mcp.server import transcode_video` and similar.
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
    wait_for_job,
)

__all__ = [
    "mcp",
    "run",
    "transcode_video",
    "start_encode2_raw",
    "get_job_status",
    "get_job_status_detailed",
    "wait_for_job",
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
]

"""Tighten auto-generated tool JSON Schemas for MCP discovery (additionalProperties: false)."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from mcp.server.fastmcp import FastMCP

from .tool_output_schemas import TOOL_OUTPUT_SCHEMAS


def forbid_additional_properties(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``schema`` with ``additionalProperties: false`` on every object node."""
    out = deepcopy(schema)
    _walk(out)
    return out


def _walk(node: Any) -> None:
    if not isinstance(node, dict):
        return

    if node.get("type") == "object" or "properties" in node:
        # Respect an explicit ``additionalProperties: True``. Schema authors
        # use it to mark intentionally-open objects — notably the upstream
        # passthrough response in ``_STATUS_OBJECT`` (Qencode ``/v1/status``
        # legitimately returns ``api_version``, ``audios``, ``duration``,
        # ``images``, ``source_size``, ``status_url``, ``texts``, ``warnings``
        # alongside the documented fields). Forcing ``false`` here caused
        # MCP ``structuredContent`` validation in clients to reject every
        # ``get_job_status`` / ``wait_for_job`` reply for completed jobs.
        # The L3 integration contract
        # (``tests/integration/contract/schemas/tool_get_job_status.json``)
        # has always declared ``additionalProperties: true`` for this reason.
        if node.get("additionalProperties") is not True:
            node["additionalProperties"] = False

    props = node.get("properties")
    if isinstance(props, dict):
        for value in props.values():
            _walk(value)

    for key in ("$defs", "definitions"):
        defs = node.get(key)
        if isinstance(defs, dict):
            for value in defs.values():
                _walk(value)

    items = node.get("items")
    if isinstance(items, dict):
        _walk(items)
    elif isinstance(items, list):
        for entry in items:
            _walk(entry)

    for key in ("allOf", "anyOf", "oneOf"):
        for entry in node.get(key, []):
            _walk(entry)

    extra = node.get("additionalProperties")
    if isinstance(extra, dict):
        _walk(extra)


def harden_registered_tool_schemas(server: FastMCP) -> None:
    """Apply strict object schemas to every tool registered on ``server``."""
    for tool in server._tool_manager.list_tools():
        tool.parameters = forbid_additional_properties(tool.parameters)
        explicit = TOOL_OUTPUT_SCHEMAS.get(tool.name)
        if explicit is not None:
            tool.fn_metadata.output_schema = forbid_additional_properties(explicit)
        elif tool.fn_metadata.output_schema is not None:
            tool.fn_metadata.output_schema = forbid_additional_properties(
                tool.fn_metadata.output_schema
            )

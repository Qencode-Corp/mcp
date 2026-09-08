"""Catalog-only stdio entrypoint for Glama directory scoring.

This is **not** a production transport and **not** an API-key mode. The hosted
connector stays OAuth over streamable HTTP at ``https://mcp.qencode.com/mcp``.

Glama's Servers catalog builds a container, speaks MCP over stdin/stdout, and
scores ``initialize`` / ``tools/list`` / ``prompts/list``. It does not have a
user OAuth session. This process:

* fills dummy env so :mod:`qencode_mcp.config` can import (no secrets);
* runs the same FastMCP tool/prompt/resource registrations as prod;
* refuses every ``tools/call``.

Do not point end users at this binary.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any

HOSTED_CONNECTOR_URL = "https://mcp.qencode.com/mcp"
INSPECT_FLAG = "QENCODE_MCP_INSPECT"

INSPECT_REFUSAL = (
    "This process is catalog introspection only (Glama stdio inspect). "
    "It lists tools and prompts; it does not run jobs or touch Qencode. "
    f"Connect an MCP client to {HOSTED_CONNECTOR_URL} with OAuth."
)

# Obviously fake origins. Config requires these at import; nothing here is a
# credential and nothing is contacted during inspect.
_DUMMY_ENV = {
    "AS_ISSUER": "https://inspect.invalid",
    "MCP_RESOURCE_URL": "https://inspect.invalid",
    "PORTAL_DERIVE_URL": "https://inspect.invalid/internal/mcp/derive-session-token",
    "QENCODE_API_BASE": "https://inspect.invalid",
    "MCP_INSTANCE_ID": "mcp-glama-inspect",
}


def ensure_inspect_env() -> None:
    """Set ``QENCODE_MCP_INSPECT`` and dummy required env if they are missing.

    Never overwrites values already in the environment (so a local debug run
    with real URLs still cannot execute tools — the call guard always refuses).
    """
    os.environ[INSPECT_FLAG] = "1"
    for key, value in _DUMMY_ENV.items():
        os.environ.setdefault(key, value)
    if os.environ.get("MCP_RS_PRIVATE_KEY_PEM") or os.environ.get("MCP_RS_PRIVATE_KEY_PEM_FILE"):
        return
    from qencode_mcp.keys import generate_es256_keypair

    pem, _jwk = generate_es256_keypair()
    os.environ["MCP_RS_PRIVATE_KEY_PEM"] = pem


def install_inspect_call_guard(mcp_instance: Any) -> None:
    """Refuse ``tools/call`` on both FastMCP 1.x paths (manager + instance)."""
    if getattr(mcp_instance, "_qencode_inspect_guard", False):
        return

    async def refuse(
        name: str,
        arguments: dict[str, Any],
        *args: Any,
        **kwargs: Any,
    ) -> None:
        del arguments, args, kwargs
        raise ValueError(f"{INSPECT_REFUSAL} (tool {name!r})")

    mcp_instance.call_tool = refuse
    manager = getattr(mcp_instance, "_tool_manager", None)
    if manager is not None and hasattr(manager, "call_tool"):
        manager.call_tool = refuse
    mcp_instance._qencode_inspect_guard = True  # type: ignore[attr-defined]


def run_inspect(mcp_instance: Any | None = None) -> None:
    """Boot stdio MCP with the inspect guard. Logs go to stderr only."""
    ensure_inspect_env()
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, force=True)
    if mcp_instance is None:
        from qencode_mcp.server import mcp as mcp_instance
    install_inspect_call_guard(mcp_instance)
    mcp_instance.run(transport="stdio")


def main() -> None:
    run_inspect()


if __name__ == "__main__":
    main()

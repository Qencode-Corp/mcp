#!/usr/bin/env python3
"""Regenerate tests/protocol/tools_list.snapshot.json after reviewed schema changes."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests._support.env import install_test_env  # noqa: E402

install_test_env()


async def main() -> None:
    import respx
    from asgi_lifespan import LifespanManager

    from tests._support.auth import mint_access_token
    from tests._support.mcp_http import McpStreamableClient
    from tests._support.mocks import register_upstream_mocks
    from tests._support.protocol import fetch_prompts_list, fetch_tools_list
    from tests._support.snapshots import dump_prompts_snapshot, dump_tools_snapshot

    tools_snapshot = ROOT / "tests" / "protocol" / "tools_list.snapshot.json"
    prompts_snapshot = ROOT / "tests" / "protocol" / "prompts_list.snapshot.json"
    hashes_path = ROOT / "tests" / "protocol" / "tool_description_hashes.json"
    resource = __import__("os").environ["MCP_RESOURCE_URL"]

    with respx.mock(assert_all_called=False) as router:
        register_upstream_mocks(
            router,
            as_jwks_url=__import__("os").environ["AS_JWKS_URL"],
            portal_derive_url=__import__("os").environ["PORTAL_DERIVE_URL"],
            qencode_api_base=__import__("os").environ["QENCODE_API_BASE"],
        )
        from qencode_mcp.server.app import build_http_app, mcp, reset_http_session

        reset_http_session()
        app = build_http_app()
        token = mint_access_token(
            resource_url=resource,
            as_issuer=__import__("os").environ["AS_ISSUER"],
        )
        async with LifespanManager(app):
            client = McpStreamableClient(app, base_url=resource, bearer_token=token)
            try:
                tools = await fetch_tools_list(client)
                prompts = await fetch_prompts_list(client)
            finally:
                await client.close()
        reset_http_session()

    dump_tools_snapshot(tools_snapshot, tools)
    dump_prompts_snapshot(prompts_snapshot, prompts)

    import hashlib
    import json

    payload = json.loads(hashes_path.read_text(encoding="utf-8"))
    payload["hashes"] = dict(
        sorted(
            (
                t["name"],
                hashlib.sha256(t["description"].encode("utf-8")).hexdigest(),
            )
            for t in json.loads(tools_snapshot.read_text(encoding="utf-8"))
        )
    )
    hashes_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {tools_snapshot}")
    print(f"Wrote {prompts_snapshot}")
    print(f"Wrote {hashes_path}")


if __name__ == "__main__":
    asyncio.run(main())

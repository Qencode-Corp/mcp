"""L1: fuzz malformed JSON-RPC against a live session (offline, deterministic)."""

from __future__ import annotations

import json
import os
import random

import pytest

from tests._support.jsonrpc import assert_http_response_is_jsonrpc_safe
from tests._support.protocol import handshake

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio, pytest.mark.fuzz]


def _malformed_payloads(rng: random.Random, count: int) -> list[bytes]:
    payloads: list[bytes] = [
        b"",
        b"{not-json",
        b"null",
        b"[]",
        b'"hello"',
        json.dumps("bare-string").encode(),
        json.dumps(123).encode(),
        json.dumps({"no": "jsonrpc"}).encode(),
        json.dumps({"jsonrpc": "1.0", "id": 1, "method": "ping"}).encode(),
        json.dumps({"jsonrpc": "2.0", "method": "ping"}).encode(),
        json.dumps({"jsonrpc": "2.0", "id": 1}).encode(),
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": 1}).encode(),
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": "x"}).encode(),
        json.dumps([{"jsonrpc": "2.0", "id": 1, "method": "ping"}]).encode(),
    ]
    methods = ["ping", "tools/list", "tools/call", "foo/bar", ""]
    while len(payloads) < count:
        choice = rng.randint(0, 9)
        if choice == 0:
            payloads.append(
                "".join(chr(rng.randint(32, 126)) for _ in range(rng.randint(1, 40))).encode(),
            )
        elif choice == 1:
            payloads.append(
                json.dumps({"jsonrpc": "2.0", "id": rng.random(), "method": "ping"}).encode(),
            )
        elif choice == 2:
            payloads.append(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": rng.randint(-10_000, 10_000),
                        "method": rng.choice(methods),
                        "params": {rng.choice(["a", "b", "name"]): rng.choice([None, 1, [], {}])},
                    },
                ).encode(),
            )
        elif choice == 3:
            payloads.append(b"{bad-json\xff")
        else:
            payloads.append(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": str(rng.randint(1, 999)),
                        "method": "tools/call",
                        "params": {
                            "name": rng.choice(["", "nope", "get_job_status"]),
                            "arguments": {},
                        },
                    },
                ).encode(),
            )
    return payloads[:count]


@pytest.mark.asyncio
async def test_malformed_jsonrpc_never_crashes_server(mcp_client) -> None:
    await handshake(mcp_client)
    iterations = int(os.environ.get("MCP_FUZZ_ITERATIONS", "1000"))
    rng = random.Random(42)
    for body in _malformed_payloads(rng, iterations):
        response = await mcp_client.post_raw(body)
        assert_http_response_is_jsonrpc_safe(response)

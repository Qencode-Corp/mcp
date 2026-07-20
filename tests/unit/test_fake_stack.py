"""L4: in-process fake eval stack (seed endpoint + MCP tools)."""

from __future__ import annotations

import os

import httpx
import pytest
from httpx import ASGITransport

from evals._support.dataset import load_case
from evals._support.fake_stack import running_fake_stack
from tests._support.auth import mint_access_token
from tests._support.jsonrpc import single_jsonrpc_message
from tests._support.mcp_http import McpStreamableClient
from tests._support.protocol import fetch_tools_list

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_eval_health_reports_ok() -> None:
    async with running_fake_stack() as (app, _fake), httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url=os.environ["MCP_RESOURCE_URL"],
    ) as http:
        response = await http.get("/eval/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["fixtures"] in {"qa", "synthetic"}


@pytest.mark.asyncio
async def test_eval_seed_then_get_job_status_via_mcp() -> None:
    case = load_case("ts_001")
    base_url = os.environ["MCP_RESOURCE_URL"]

    async with running_fake_stack() as (app, _fake):
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app),
            base_url=base_url,
        ) as http:
            seed_response = await http.post(
                "/eval/seed",
                json={"reset": True, "fake_setup": case.fake_setup},
            )
            assert seed_response.status_code == 200
            seeded = seed_response.json()
            assert seeded["ok"] is True
            assert "abc123" in seeded["job_tokens"]

        token = mint_access_token(
            resource_url=base_url,
            as_issuer=os.environ["AS_ISSUER"],
        )
        client = McpStreamableClient(app, base_url=base_url, bearer_token=token)
        try:
            tools = await fetch_tools_list(client)
            tool_names = {t["name"] for t in tools}
            assert "get_job_status" in tool_names

            response = await client.request(
                "tools/call",
                {"name": "get_job_status", "arguments": {"task_token": "abc123"}},
                request_id=3,
            )
            message = single_jsonrpc_message(response)
            assert "error" not in message, message
            structured = message["result"].get("structuredContent") or {}
            assert structured.get("status") == "completed"
        finally:
            await client.close()


@pytest.mark.asyncio
async def test_eval_seed_storage_roundtrip_via_mcp() -> None:
    """Seed a bucket, ingest a public URL into it, then list + link the object."""
    base_url = os.environ["MCP_RESOURCE_URL"]
    storage_setup = {
        "storage": {
            "buckets": [{"name": "assets", "region": "us-west"}],
        }
    }

    async with running_fake_stack() as (app, _fake):
        async with httpx.AsyncClient(
            transport=ASGITransport(app=app),
            base_url=base_url,
        ) as http:
            seed_response = await http.post(
                "/eval/seed",
                json={"reset": True, "fake_setup": storage_setup},
            )
            assert seed_response.status_code == 200
            assert seed_response.json()["ok"] is True

        token = mint_access_token(
            resource_url=base_url,
            as_issuer=os.environ["AS_ISSUER"],
        )
        client = McpStreamableClient(app, base_url=base_url, bearer_token=token)
        try:
            tools = await fetch_tools_list(client)
            tool_names = {t["name"] for t in tools}
            assert {"list_buckets", "download_url_to_bucket", "list_objects"} <= tool_names

            buckets = await _call_structured(client, "list_buckets", {}, request_id=3)
            assert [b["name"] for b in buckets["buckets"]] == ["assets"]

            ingested = await _call_structured(
                client,
                "download_url_to_bucket",
                {
                    "source_url": "https://cdn.example.com/raw/master.mp4",
                    "bucket": "assets",
                    "key": "masters/master.mp4",
                },
                request_id=4,
            )
            assert ingested["status"] == "uploaded"
            assert ingested["size_bytes"] > 0

            listed = await _call_structured(
                client, "list_objects", {"bucket": "assets"}, request_id=5
            )
            assert [o["key"] for o in listed["objects"]] == ["masters/master.mp4"]

            link = await _call_structured(
                client,
                "get_download_url",
                {"bucket": "assets", "key": "masters/master.mp4"},
                request_id=6,
            )
            assert link["url"].startswith("https://eval-storage.qencode.com/")
        finally:
            await client.close()


async def _call_structured(
    client: McpStreamableClient,
    name: str,
    arguments: dict,
    *,
    request_id: int,
) -> dict:
    response = await client.request(
        "tools/call",
        {"name": name, "arguments": arguments},
        request_id=request_id,
    )
    message = single_jsonrpc_message(response)
    assert "error" not in message, message
    return message["result"].get("structuredContent") or {}

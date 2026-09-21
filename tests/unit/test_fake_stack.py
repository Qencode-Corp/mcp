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
async def test_eval_seed_result_file_then_fetch_via_mcp() -> None:
    """Seed a case with a result FILE, then walk status → file the way an agent does.

    The L4 cases for ``fetch_job_result`` (ts_021 … ts_025) are only meaningful
    if the fake stack really serves the file the status points at, and their own
    pass/fail signal lives behind an LLM run. This test pins the plumbing
    offline: the seeded ``texts[]`` pointer, the URL an agent has to assemble
    from it, and the body that comes back.
    """
    case = load_case("ts_021")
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
            assert "vires1" in seed_response.json()["job_tokens"]

        token = mint_access_token(
            resource_url=base_url,
            as_issuer=os.environ["AS_ISSUER"],
        )
        client = McpStreamableClient(app, base_url=base_url, bearer_token=token)
        try:
            tools = await fetch_tools_list(client)
            assert "fetch_job_result" in {t["name"] for t in tools}

            status = await _call_structured(
                client, "get_job_status", {"task_token": "vires1"}, request_id=3
            )
            entry = status["texts"][0]
            # The pointer, not the answer: folder in `url`, filename in storage.
            assert entry["meta"]["categories"] is None
            file_url = f"{entry['url'].rstrip('/')}/{entry['storage']['names']['json']}"

            result = await _call_structured(
                client, "fetch_job_result", {"url": file_url}, request_id=4
            )
            assert result["size_bytes"] > 0
            assert result["result_json"]["categories"][0]["name"] == "Kitesurfing"
            # The case pins this exact URL, so a change in either the fake's
            # layout or the case would surface here rather than as a flaky eval.
            assert file_url == case.expected_tool_calls[0].args_must_include["url"]
        finally:
            await client.close()


@pytest.mark.asyncio
async def test_eval_seeded_object_content_is_readable_via_fetch_job_result() -> None:
    """Bucket object → presigned link → server-side read (the ts_025 recovery path)."""
    case = load_case("ts_025")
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

        token = mint_access_token(
            resource_url=base_url,
            as_issuer=os.environ["AS_ISSUER"],
        )
        client = McpStreamableClient(app, base_url=base_url, bearer_token=token)
        try:
            await fetch_tools_list(client)
            link = await _call_structured(
                client,
                "get_download_url",
                {"bucket": "vi-results", "key": "analysis/search.json"},
                request_id=3,
            )
            result = await _call_structured(
                client, "fetch_job_result", {"url": link["url"]}, request_id=4
            )
            assert result["result_json"]["result"][0]["label"] == "avalanche"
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

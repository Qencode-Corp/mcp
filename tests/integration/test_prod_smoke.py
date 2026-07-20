"""L3 prod smoke — after every deploy to mcp.qencode.com.

These tests intentionally do NOT create jobs and do NOT need our QA
credentials. They are gated by ``L3_PROD_URL`` rather than ``L3_RESOURCE_URL``
so they can be run from a separate post-deploy workflow without dragging
in the full QA L3 env.
"""

from __future__ import annotations

import os

import httpx
import pytest

pytestmark = [pytest.mark.l3, pytest.mark.l3_prod]


def _prod_url() -> str:
    url = os.environ.get("L3_PROD_URL")
    if not url:
        pytest.skip("L3_PROD_URL is not set — prod smoke disabled")
    return url.rstrip("/")


async def test_prod_jwks_returns_keys() -> None:
    """#27 — same as the QA jwks smoke, but on the production URL."""
    url = f"{_prod_url()}/.well-known/jwks.json"
    async with httpx.AsyncClient(timeout=10.0) as http:
        resp = await http.get(url)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("keys"), f"expected non-empty JWKS, got {body}"

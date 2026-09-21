"""Local eval stack: real MCP server + respx-mocked upstream + FakeQencode."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx
import respx
from asgi_lifespan import LifespanManager
from starlette.requests import Request
from starlette.responses import JSONResponse

from evals._support.eval_auth import jwks_document
from evals._support.fake_seed import apply_fake_setup, apply_storage_setup
from tests._support.mocks import register_upstream_mocks
from tests.unit._fakes.fixture_catalog import default_fixtures_dir
from tests.unit._fakes.qencode import FakeQencode
from tests.unit._fakes.storage import FakeStorage

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

_fake_ref: FakeQencode | None = None
_storage_ref: FakeStorage | None = None
_routes_registered = False


@dataclass(frozen=True)
class SeedResult:
    ok: bool
    job_tokens: list[str]
    auto_complete_after_polls: int


def create_fake_qencode() -> FakeQencode:
    """QA fixture-backed fake when ``evals/fixtures/qa/manifest.json`` exists."""
    if default_fixtures_dir() is not None:
        return FakeQencode.from_qa_fixtures(auto_complete_after_polls=2)
    return FakeQencode(auto_complete_after_polls=2)


def register_eval_routes(mcp: MCPServer) -> None:
    """Attach ``/eval/health`` and ``/eval/seed`` to the MCP Starlette app."""
    global _routes_registered
    if _routes_registered:
        return
    _routes_registered = True

    @mcp.custom_route("/eval/as-jwks", methods=["GET"])
    async def eval_as_jwks(_request: Request) -> JSONResponse:
        return JSONResponse(jwks_document())

    @mcp.custom_route("/eval/health", methods=["GET"])
    async def eval_health(_request: Request) -> JSONResponse:
        fake = _fake_ref
        return JSONResponse(
            {
                "ok": True,
                "fixtures": "qa" if default_fixtures_dir() else "synthetic",
                "jobs": len(fake.jobs) if fake else 0,
            }
        )

    @mcp.custom_route("/eval/seed", methods=["POST"])
    async def eval_seed(request: Request) -> JSONResponse:
        fake = _fake_ref
        if fake is None:
            return JSONResponse({"ok": False, "error": "stack not ready"}, status_code=503)
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "error": "expected JSON object"}, status_code=400)
        if body.get("reset", True):
            fake.reset()
            if _storage_ref is not None:
                _storage_ref.reset()
        setup = body.get("fake_setup")
        if setup is None and "jobs" in body:
            setup = body
        apply_fake_setup(fake, setup)
        if _storage_ref is not None:
            apply_storage_setup(_storage_ref, setup)
        return JSONResponse(
            {
                "ok": True,
                "job_tokens": sorted(fake.jobs.keys()),
                "auto_complete_after_polls": fake.auto_complete_after_polls,
            }
        )


def seed_fake_stack(
    base_url: str,
    fake_setup: dict[str, Any] | None,
    *,
    reset: bool = True,
    timeout: float = 10.0,
) -> SeedResult:
    """POST ``fake_setup`` to a running ``serve_fake_stack`` process."""
    payload: dict[str, Any] = {"reset": reset}
    if fake_setup is not None:
        payload["fake_setup"] = fake_setup
    response = httpx.post(
        f"{base_url.rstrip('/')}/eval/seed",
        json=payload,
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    return SeedResult(
        ok=bool(data.get("ok")),
        job_tokens=list(data.get("job_tokens") or []),
        auto_complete_after_polls=int(data.get("auto_complete_after_polls") or 1),
    )


def _register_upstream(
    router: respx.MockRouter, fake: FakeQencode, storage: FakeStorage
) -> None:
    from qencode_mcp.config import config

    as_jwks_url = config.AS_JWKS_URL
    # L4 stack serves JWKS at /eval/as-jwks and signs tokens with the shared eval
    # key. respx intercepts outbound httpx from QencodeTokenVerifier — without
    # jwks_document() it would return tests._support.auth's per-process key → 401.
    as_jwks_json = jwks_document() if "/eval/as-jwks" in as_jwks_url else None
    register_upstream_mocks(
        router,
        as_jwks_url=as_jwks_url,
        portal_derive_url=os.environ["PORTAL_DERIVE_URL"],
        qencode_api_base=os.environ["QENCODE_API_BASE"],
        qencode_fake=fake,
        as_jwks_json=as_jwks_json,
        portal_storage_derive_url=config.PORTAL_STORAGE_DERIVE_URL,
        storage_fake=storage,
    )


def _build_mcp_app(fake: FakeQencode, storage: FakeStorage) -> Any:
    global _fake_ref, _storage_ref
    _fake_ref = fake
    _storage_ref = storage
    from qencode_mcp.server.app import mcp

    register_eval_routes(mcp)
    from qencode_mcp.server.app import build_http_app, reset_http_session

    reset_http_session(mcp)
    return build_http_app(mcp)


@asynccontextmanager
async def running_fake_stack() -> AsyncIterator[tuple[Any, FakeQencode]]:
    """In-process stack for tests (respx + MCP ASGI lifespan)."""
    fake = create_fake_qencode()
    storage = FakeStorage()
    with respx.mock(assert_all_called=False) as router:
        _register_upstream(router, fake, storage)
        app = _build_mcp_app(fake, storage)
        try:
            async with LifespanManager(app):
                yield app, fake
        finally:
            from qencode_mcp.server.app import mcp, reset_http_session

            reset_http_session(mcp)
            global _fake_ref, _storage_ref
            _fake_ref = None
            _storage_ref = None


def run_fake_stack(*, host: str = "127.0.0.1", port: int = 8080) -> None:
    """Blocking HTTP server for Claude CLI evals (terminal 1)."""
    import uvicorn

    fake = create_fake_qencode()
    storage = FakeStorage()
    with respx.mock(assert_all_called=False) as router:
        _register_upstream(router, fake, storage)
        app = _build_mcp_app(fake, storage)
        uvicorn.run(app, host=host, port=port, log_level="info")

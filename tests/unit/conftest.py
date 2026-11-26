"""Fixtures for L2 unit tests (stateful Qencode fake)."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
import respx
from mcp.server.auth.middleware.auth_context import auth_context_var

from tests._support.mocks import register_upstream_mocks
from tests._support.tool_context import reset_tool_client
from tests.unit._fakes.qencode import FakeQencode
from tests.unit._fakes.storage import FakeStorage


@pytest.fixture(autouse=True)
def _reset_as_jwks_url() -> Iterator[None]:
    """Undo ``configure_shared_eval_as()`` so L4 tests do not leak into L2."""
    default = f"{os.environ['AS_ISSUER']}/.well-known/jwks.json"
    os.environ["AS_JWKS_URL"] = default
    try:
        from qencode_mcp.config import config

        config.AS_JWKS_URL = default
    except ImportError:
        pass
    yield


@pytest.fixture(autouse=True)
def _clear_auth_context() -> None:
    token = auth_context_var.set(None)
    yield
    auth_context_var.reset(token)


@pytest.fixture(autouse=True)
def _isolate_tool_globals() -> None:
    reset_tool_client()
    yield
    reset_tool_client()


@pytest.fixture
def fake_qencode() -> FakeQencode:
    return FakeQencode(auto_complete_after_polls=2)


@pytest.fixture
def fake_storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def respx_with_fake(
    fake_qencode: FakeQencode, fake_storage: FakeStorage
) -> Iterator[tuple[respx.MockRouter, FakeQencode]]:
    from qencode_mcp.config import config

    with respx.mock(assert_all_called=False) as router:
        register_upstream_mocks(
            router,
            as_jwks_url=os.environ["AS_JWKS_URL"],
            portal_derive_url=os.environ["PORTAL_DERIVE_URL"],
            qencode_api_base=os.environ["QENCODE_API_BASE"],
            qencode_fake=fake_qencode,
            portal_storage_derive_url=config.PORTAL_STORAGE_DERIVE_URL,
            storage_fake=fake_storage,
        )
        yield router, fake_qencode


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests._support import fake_dns

    fake_dns.install(monkeypatch)

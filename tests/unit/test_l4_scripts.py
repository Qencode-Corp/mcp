"""L4 doctor and managed fake stack."""

from __future__ import annotations

import os

import pytest

from evals._support.eval_auth import configure_shared_eval_as
from evals._support.l4_doctor import doctor_ok, run_doctor
from evals._support.l4_stack import (
    ManagedFakeStack,
    stack_is_healthy,
    stack_supports_eval_auth,
)
from evals._support.mcp_probe import fetch_tool_names
from evals._support.profiles import get_profile, resolve_bearer

pytestmark = pytest.mark.unit


def test_doctor_baseline_without_claude() -> None:
    checks = run_doctor(require_claude=False)
    assert doctor_ok(checks, for_llm_run=False)


def test_managed_stack_exposes_mcp_tools() -> None:
    if os.environ.get("NO_NETWORK") == "1":
        pytest.skip("spawns local fake MCP stack (localhost connects forbidden offline)")
    configure_shared_eval_as()
    if stack_is_healthy() and not stack_supports_eval_auth():
        pytest.skip("stale process on :8080 — stop old serve_fake_stack.py and retry")
    profile = get_profile("fake")
    bearer = resolve_bearer(profile)
    with ManagedFakeStack(bearer_token=bearer, mcp_url=profile.mcp_url):
        names = fetch_tool_names(profile.mcp_url, bearer)
    assert "get_job_status" in names

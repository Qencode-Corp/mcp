"""L4 doctor, managed fake stack, and the trace tool-name filter."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from evals._support.eval_auth import configure_shared_eval_as
from evals._support.l4_doctor import doctor_ok, run_doctor
from evals._support.l4_stack import (
    ManagedFakeStack,
    stack_is_healthy,
    stack_supports_eval_auth,
)
from evals._support.mcp_local import QENCODE_TOOL_NAMES
from evals._support.mcp_probe import fetch_tool_names
from evals._support.profiles import get_profile, resolve_bearer

pytestmark = pytest.mark.unit

_TOOLS_SNAPSHOT = Path(__file__).resolve().parents[1] / "protocol" / "tools_list.snapshot.json"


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


def test_trace_filter_lists_every_served_tool() -> None:
    """``QENCODE_TOOL_NAMES`` must match the served surface exactly.

    The set filters which calls are recorded from the Claude CLI stream, so a
    tool missing from it is invisible to every scorer: the model can call it,
    get a correct answer, and the case still fails with ``got []``. That is a
    silent false-negative — the failure looks like a model regression, not a
    harness gap. Compared against the ``tools/list`` snapshot rather than a
    hand-written list so adding a tool fails here instead of in a weekly run.
    """
    served = {
        entry["name"] for entry in json.loads(_TOOLS_SNAPSHOT.read_text(encoding="utf-8"))
    }
    assert served == QENCODE_TOOL_NAMES, (
        "trace filter drifted from the served tools — "
        f"missing: {sorted(served - QENCODE_TOOL_NAMES)}, "
        f"stale: {sorted(QENCODE_TOOL_NAMES - served)}. "
        "Update evals/_support/mcp_local.py::QENCODE_TOOL_NAMES."
    )

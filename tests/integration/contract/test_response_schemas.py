"""Lock the shape of Qencode REST responses we depend on.

These tests fail when Qencode silently changes its response format. They
do NOT fail on additive changes (extra fields are tolerated everywhere).
The four schemas live next to this file in ``schemas/``.

Tests share a single submitted job to avoid burning four jobs from the
budget for what is effectively one E2E flow.

Validation uses ``Draft202012Validator.iter_errors`` (matching the
``$schema`` declared in each file) rather than ``jsonschema.validate``.
The two differ in one critical way: ``validate`` raises on the FIRST
``ValidationError`` and stops. With eight fields drifting at once
(realistic when Qencode bumps a response shape), ``validate`` would
report just one and hide the rest — the operator fixes that one,
re-runs, sees the next, fixes it, re-runs… eight iterations.

Phase 2 §"Contract drift detection" calls this out explicitly:
``jsonschema(allErrors=True)``. The Python ``jsonschema`` package has
no boolean named ``allErrors`` — the idiomatic equivalent is
``iter_errors`` (returns an iterator over every violation), which is
exactly what ``_assert_matches`` collects below.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from qencode_mcp import bridge
from qencode_mcp.client import QencodeClient
from tests.integration._support.env import L3Config
from tests.integration._support.job_budget import JobBudget
from tests.integration._support.naming import payload_tag
from tests.integration._support.presets import qa_mp4_240p_baseline
from tests.integration._support.seed import SeedVideo

pytestmark = [pytest.mark.l3, pytest.mark.l3_creates_jobs, pytest.mark.l3_full_only]


_SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"


def _schema(name: str) -> dict:
    return json.loads((_SCHEMAS_DIR / f"{name}.json").read_text())


def _format_error(err: ValidationError) -> str:
    """One-line summary of a single ``ValidationError``.

    ``ValidationError.__str__`` dumps the entire instance + schema path —
    fine for a single failure, deafening when 8 errors pile up. We trim
    to ``<json-pointer>: <message>`` so the operator can scan the list
    in one screen.
    """
    pointer = "/" + "/".join(str(p) for p in err.absolute_path) if err.absolute_path else "<root>"
    return f"  - {pointer}: {err.message}"


def _assert_matches(schema_name: str, instance: dict) -> None:
    """Validate ``instance`` against ``schemas/<schema_name>.json`` aggregating ALL errors.

    Raises ``AssertionError`` listing every violation (Phase 2's
    ``allErrors=True`` semantic). On success returns silently.
    """
    validator = Draft202012Validator(_schema(schema_name))
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
    if not errors:
        return
    lines = [
        f"contract drift detected against schemas/{schema_name}.json — "
        f"{len(errors)} violation(s):",
        *[_format_error(e) for e in errors],
        "",
        "Per Phase 2 §'Contract drift detection': do NOT auto-update the schema. "
        "Check the Qencode changelog, file a ticket, decide whether the "
        "connector should change first.",
    ]
    raise AssertionError("\n".join(lines))


@pytest.fixture(scope="module")
async def captured_responses(
    l3_config: L3Config,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> dict:
    """Submit one tiny job; capture raw responses at each stage."""
    l3_budget.charge()
    bridge._session_cache.clear()
    session_token = await bridge.derive_session_token(
        l3_config.user_sub, l3_config.project_id
    )
    async with QencodeClient() as client:
        create_resp = await client._post("/v1/create_task", {"token": session_token})
        task_token = create_resp["task_token"]

        query = {
            "query": {
                "source": seed_videos["tiny_mp4"].url,
                "encoder_version": 2,
                "format": [qa_mp4_240p_baseline()],
            }
        }
        start_resp = await client.start_encode2(
            session_token, task_token, query, payload=payload_tag("contract_drift")
        )

        initial_status = await client.status(session_token, task_token)

        deadline = time.monotonic() + 300
        terminal: dict = {}
        while time.monotonic() < deadline:
            terminal = await client.status(session_token, task_token)
            if terminal.get("status") in {"completed", "error", "failed"} or terminal.get(
                "error"
            ):
                break
            await asyncio.sleep(5)

    return {
        "create": create_resp,
        "start": start_resp,
        "status_initial": initial_status,
        "status_terminal": terminal,
    }


async def test_create_task_response_matches_schema(captured_responses: dict) -> None:
    """#20 — /v1/create_task shape is what we read in QencodeClient."""
    _assert_matches("create_task", captured_responses["create"])


async def test_start_encode2_response_matches_schema(captured_responses: dict) -> None:
    """#21 — /v1/start_encode2 shape stays compatible."""
    _assert_matches("start_encode2", captured_responses["start"])


async def test_status_initial_response_matches_schema(captured_responses: dict) -> None:
    """#22 — early /v1/status (job not yet terminal) keeps the same field names."""
    _assert_matches("status_initial", captured_responses["status_initial"])


async def test_status_terminal_response_matches_schema(
    captured_responses: dict,
) -> None:
    """#23 — terminal status carries the ``videos[]`` array we rely on for output URLs."""
    terminal = captured_responses["status_terminal"]
    if terminal.get("status") != "completed":
        pytest.skip(
            f"Terminal status was {terminal.get('status')!r}, not 'completed'; "
            f"skipping the contract assertion for videos[]."
        )
    _assert_matches("status_terminal", terminal)

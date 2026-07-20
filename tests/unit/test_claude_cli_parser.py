"""L4: Claude CLI stream-json parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from evals._support.claude_cli import (
    normalize_tool_name,
    parse_stream_json,
    parse_stream_json_lines,
)
from evals._support.dataset import load_case
from evals._support.scorers import score_case

pytestmark = pytest.mark.unit

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "claude_stream_ts_001.jsonl"


def test_normalize_strips_mcp_prefix() -> None:
    assert normalize_tool_name("mcp__qencode-local__get_job_status") == "get_job_status"


def test_parse_fixture_extracts_qencode_tool_call() -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    events, trace = parse_stream_json(text)
    assert len(events) >= 3
    assert len(trace.tool_calls) == 1
    assert trace.tool_calls[0].name == "get_job_status"
    assert trace.tool_calls[0].arguments["task_token"] == "abc123"
    assert trace.assistant_text == "Job abc123 is completed."


def test_fixture_trace_scores_ts_001() -> None:
    _, trace = parse_stream_json_lines(FIXTURE.read_text(encoding="utf-8").splitlines())
    report = score_case(load_case("ts_001"), trace)
    assert report.passed


def test_parse_fetch_qencode_doc() -> None:
    lines = [
        '{"type":"assistant","message":{"content":[{"type":"tool_use","id":"t1",'
        '"name":"mcp__qencode-local__fetch_qencode_doc",'
        '"input":{"uri":"qencode://recipe/mp4_ladder"}}]}}',
    ]
    _, trace = parse_stream_json_lines(lines)
    assert [c.name for c in trace.tool_calls] == ["fetch_qencode_doc"]
    assert trace.tool_calls[0].arguments["uri"] == "qencode://recipe/mp4_ladder"


def test_ignores_non_qencode_tools() -> None:
    lines = [
        '{"type":"assistant","message":{"content":[{"type":"tool_use","id":"t1",'
        '"name":"Bash","input":{"command":"ls"}}]}}',
        '{"type":"assistant","message":{"content":[{"type":"tool_use","id":"t2",'
        '"name":"mcp__qencode-local__get_job_status","input":{"task_token":"x"}}]}}',
    ]
    _, trace = parse_stream_json_lines(lines)
    assert [c.name for c in trace.tool_calls] == ["get_job_status"]

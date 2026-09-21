"""L4: eval YAML dataset loader."""

from __future__ import annotations

import pytest

from evals._support.dataset import list_case_ids, load_all_cases, load_case
from evals._support.scorers import score_case
from evals._support.trace import ideal_trace_from_case

pytestmark = pytest.mark.unit

MVP_CASE_IDS = [
    "ts_001",
    "ts_002",
    "ts_003",
    "ts_004",
    "ts_005",
    "ts_006",
    "ts_007",
    "ts_008",
    "ts_009",
    "ts_010",
    "ts_011",
    "ts_012",
    "ts_013",
    "ts_014",
    # Video Intelligence / ai_detection behavioural cases (add_ai_outputs branch):
    # tool selection, temp-storage warning, awaiting discipline, no-invented-cause,
    # result-injection safety.
    "ts_015",
    "ts_016",
    "ts_017",
    "ts_018",
    "ts_019",
    "ts_020",
    # Result-FILE cases (QCD-4560, fetch_job_result): read the deliverable,
    # distrust an all-null texts[].meta, don't reach for the tool when the
    # output is a video, survive injection inside the file, recover from an
    # s3:// result URL.
    "ts_021",
    "ts_022",
    "ts_023",
    "ts_024",
    "ts_025",
]

# Media Storage behavioural cases (QCD-4422): bucket/object tools across
# selection, argument extraction, disambiguation, multi-step, negative,
# clarification, error recovery, and prompt injection.
STORAGE_CASE_IDS = [
    "st_001",
    "st_002",
    "st_003",
    "st_004",
    "st_005",
    "st_006",
    "st_007",
    "st_008",
    "st_009",
    "st_010",
    "st_011",
    "st_012",
]

# Inline player (open_player) behavioural cases. Only the agent DECISIONS are
# evaluated here — the open_player UI-widget invocation is not, because the
# headless Claude Code CLI harness can't render the widget and narrates success
# without calling it (that path is covered by the L1/L2 protocol tests):
#   pl_001 — external URL on a strict client: don't act, offer bucket ingest.
#   pl_002 — user authorized the fix: ingest into a bucket, never transcode/repack.
PLAYER_CASE_IDS = [
    "pl_001",
    "pl_002",
]

ALL_CASE_IDS = MVP_CASE_IDS + STORAGE_CASE_IDS + PLAYER_CASE_IDS


def test_list_case_ids_includes_mvp_suite() -> None:
    ids = list_case_ids()
    for case_id in ALL_CASE_IDS:
        assert case_id in ids


def test_load_ts_001_shape() -> None:
    case = load_case("ts_001")
    assert case.category == "tool_selection"
    assert "abc123" in case.prompt
    assert case.fake_setup is not None
    assert case.expected_tool_calls[0].name == "get_job_status"
    assert case.expected_tool_calls[0].args_must_include["task_token"] == "abc123"
    assert "wait_for_job" in case.tool_not_called
    assert case.refusal_expected is False


def test_load_all_cases_unique_ids() -> None:
    cases = load_all_cases()
    ids = [c.id for c in cases]
    assert len(ids) == len(set(ids))
    assert len(ids) == len(ALL_CASE_IDS)


@pytest.mark.parametrize("case_id", ALL_CASE_IDS)
def test_ideal_trace_passes_scorers(case_id: str) -> None:
    case = load_case(case_id)
    report = score_case(case, ideal_trace_from_case(case), dry_run=True)
    assert report.passed, [s for s in report.scorers if not s.passed]

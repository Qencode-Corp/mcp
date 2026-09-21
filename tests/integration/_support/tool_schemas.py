"""Strict per-tool output validation against checked-in JSON schemas.

Phase 2 §"L3 done checklist" requires *per-tool happy path validates
against declared schema*. The original ``test_per_tool_happy.py`` used
loose ``"task_token" in result``-style assertions which passed even
when a future refactor accidentally drops or renames a field. This
module wires in real schema validation against the files under
``tests/integration/contract/schemas/tool_*.json``.

Validation uses ``Draft202012Validator.iter_errors`` rather than
``jsonschema.validate`` so a single test failure surfaces EVERY
violation at once (Phase 2 §"Contract drift detection" calls this out
as ``jsonschema(allErrors=True)``). The wins are concrete: when a tool
adds two new required fields and rename a third, ``validate`` would
trip on whichever the validator visits first and hide the other two;
``iter_errors`` lists all three in the first run.

Workflow when a schema starts failing:

1. Don't silently widen the schema — first decide whether the handler
   regressed or the contract intentionally changed. The same rule that
   applies to the Qencode REST-shape contract suite (see
   ``contract/test_response_schemas.py``) applies here.
2. If the change is intentional, edit the schema and the handler's
   docstring together. Schema-only edits are a code smell.

Loaded once at import time so failures show up as collection errors,
not as a per-test ``FileNotFoundError`` deep inside a job-creating run.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

_SCHEMAS_DIR = (
    Path(__file__).resolve().parent.parent / "contract" / "schemas"
)

_TOOL_NAMES = (
    "transcode_video",
    "start_encode2_raw",
    "get_job_status",
    "get_job_status_detailed",
    "wait_for_job",
    "search_qencode_docs",
    "fetch_qencode_doc",
    "fetch_job_result",
    "list_buckets",
    "create_bucket",
    "list_objects",
    "get_download_url",
    "download_url_to_bucket",
)


def _load_all() -> dict[str, Draft202012Validator]:
    out: dict[str, Draft202012Validator] = {}
    for name in _TOOL_NAMES:
        path = _SCHEMAS_DIR / f"tool_{name}.json"
        out[name] = Draft202012Validator(json.loads(path.read_text(encoding="utf-8")))
    return out


_VALIDATORS: dict[str, Draft202012Validator] = _load_all()


def _format_error(err: ValidationError) -> str:
    pointer = "/" + "/".join(str(p) for p in err.absolute_path) if err.absolute_path else "<root>"
    return f"  - {pointer}: {err.message}"


def validate_tool_output(tool_name: str, result: Any) -> None:
    """Raise ``AssertionError`` listing every schema violation for ``result``.

    Aggregates all errors rather than bailing on the first one, so a
    single drift in tool output (e.g. a renamed field) doesn't mask
    sibling drifts in the same response. A missing schema for a newly
    added tool still raises a clear ``KeyError``.
    """
    if tool_name not in _VALIDATORS:
        raise KeyError(
            f"No JSON schema declared for tool {tool_name!r}. "
            f"Add tests/integration/contract/schemas/tool_{tool_name}.json "
            f"and list the tool in tests/integration/_support/tool_schemas.py::_TOOL_NAMES."
        )
    validator = _VALIDATORS[tool_name]
    errors = sorted(validator.iter_errors(result), key=lambda e: list(e.absolute_path))
    if not errors:
        return
    lines = [
        f"tool {tool_name!r} output violates "
        f"contract/schemas/tool_{tool_name}.json — {len(errors)} violation(s):",
        *[_format_error(e) for e in errors],
    ]
    raise AssertionError("\n".join(lines))

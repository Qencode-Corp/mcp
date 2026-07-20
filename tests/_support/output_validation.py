"""Validate tool handler return values against tools/list outputSchema (L2 category C)."""

from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator

from tests._support.schemas import assert_valid_json_schema


def assert_result_matches_output_schema(
    result: dict[str, Any],
    output_schema: dict[str, Any],
    *,
    label: str,
) -> None:
    assert_valid_json_schema(output_schema, label=f"{label}.outputSchema")
    Draft202012Validator(output_schema).validate(result)

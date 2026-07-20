"""JSON Schema helpers shared by L1 discovery and L2 output validation."""

from __future__ import annotations

import re
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

# MCP tool names: lowercase snake_case, leading alpha.
TOOL_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")

MIN_TOOL_DESCRIPTION_LEN = 20


def assert_valid_json_schema(schema: dict[str, Any], *, label: str) -> None:
    """Compile-check a schema (meta-validation)."""
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise AssertionError(f"{label} is not valid JSON Schema: {exc}") from exc


def assert_strict_object_schema(schema: dict[str, Any], *, label: str) -> None:
    """MCP tools must expose closed object input schemas."""
    assert_valid_json_schema(schema, label=label)
    got_type = schema.get("type")
    assert got_type == "object", f"{label}.type must be 'object', got {got_type!r}"
    assert schema.get("additionalProperties") is False, (
        f"{label}.additionalProperties must be false, got {schema.get('additionalProperties')!r}"
    )

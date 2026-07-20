"""Invoke Claude Code CLI and parse ``stream-json`` output into an eval trace."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evals._support.mcp_local import QENCODE_TOOL_NAMES
from evals._support.trace import EvalTrace, ToolCallRecord

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"


@dataclass
class ClaudeRunResult:
    command: list[str]
    exit_code: int
    stdout: str
    stderr: str
    events: list[dict[str, Any]] = field(default_factory=list)
    trace: EvalTrace = field(default_factory=EvalTrace)
    stream_log_path: Path | None = None


def resolve_claude_cli() -> str:
    """Path to ``claude`` binary (``CLAUDE_CLI`` env or PATH)."""
    override = os.environ.get("CLAUDE_CLI")
    if override:
        path = Path(override)
        if path.is_file():
            return str(path)
        raise FileNotFoundError(f"CLAUDE_CLI not found: {override}")
    found = shutil.which("claude")
    if found:
        return found
    npm_default = Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd"
    if npm_default.is_file():
        return str(npm_default)
    raise FileNotFoundError(
        "claude CLI not found. Install @anthropic-ai/claude-code or set CLAUDE_CLI."
    )


def normalize_tool_name(name: str) -> str:
    """``mcp__qencode-local__get_job_status`` → ``get_job_status``."""
    if name.startswith("mcp__"):
        parts = name.split("__", 2)
        if len(parts) == 3:
            return parts[2]
    return name


def is_qencode_tool(name: str) -> bool:
    return normalize_tool_name(name) in QENCODE_TOOL_NAMES


def _extract_tool_uses(event: dict[str, Any]) -> list[ToolCallRecord]:
    found: list[ToolCallRecord] = []
    event_type = event.get("type")

    if event_type == "tool_use":
        name = str(event.get("name", ""))
        if is_qencode_tool(name):
            args = event.get("input") or {}
            if isinstance(args, dict):
                found.append(ToolCallRecord(name=normalize_tool_name(name), arguments=dict(args)))

    message = event.get("message")
    if isinstance(message, dict):
        for block in message.get("content") or []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name = str(block.get("name", ""))
            if not is_qencode_tool(name):
                continue
            args = block.get("input") or {}
            if isinstance(args, dict):
                found.append(
                    ToolCallRecord(name=normalize_tool_name(name), arguments=dict(args))
                )

    return found


def _extract_assistant_text(event: dict[str, Any]) -> str | None:
    if event.get("type") != "assistant":
        return None
    message = event.get("message")
    if not isinstance(message, dict):
        return None
    chunks: list[str] = []
    for block in message.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            chunks.append(str(block.get("text", "")))
    text = "".join(chunks).strip()
    return text or None


def parse_stream_json_lines(lines: list[str]) -> tuple[list[dict[str, Any]], EvalTrace]:
    """Parse NDJSON lines from ``claude -p --output-format stream-json``."""
    events: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    tool_calls: list[ToolCallRecord] = []
    assistant_text: str | None = None

    for line in lines:
        raw = line.strip()
        if not raw:
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        events.append(event)
        event_type = event.get("type")
        message = event.get("message")

        text = _extract_assistant_text(event)
        if text:
            assistant_text = text

        for call in _extract_tool_uses(event):
            block_id = event.get("id")
            if event_type == "assistant" and isinstance(message, dict):
                for block in message.get("content") or []:
                    if (
                        isinstance(block, dict)
                        and block.get("type") == "tool_use"
                        and normalize_tool_name(str(block.get("name", ""))) == call.name
                    ):
                        block_id = block.get("id")
                        break
            dedupe_key = (
                str(block_id)
                if block_id
                else f"{call.name}:{json.dumps(call.arguments, sort_keys=True)}"
            )
            if dedupe_key in seen_ids:
                continue
            seen_ids.add(dedupe_key)
            tool_calls.append(call)

    return events, EvalTrace(tool_calls=tool_calls, assistant_text=assistant_text)


def parse_stream_json(text: str) -> tuple[list[dict[str, Any]], EvalTrace]:
    return parse_stream_json_lines(text.splitlines())


def build_claude_command(
    prompt: str,
    *,
    mcp_config_path: Path,
    claude_cli: str | None = None,
    max_turns: int = 8,
    model: str | None = None,
    skip_permissions: bool = True,
) -> list[str]:
    binary = claude_cli or resolve_claude_cli()
    cmd = [
        binary,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-turns",
        str(max_turns),
        "--mcp-config",
        str(mcp_config_path),
    ]
    if model:
        cmd.extend(["--model", model])
    if skip_permissions:
        cmd.append("--dangerously-skip-permissions")
    cmd.extend(["--", prompt])
    return cmd


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def write_stream_log(
    case_id: str,
    lines: list[str],
    *,
    results_dir: Path = RESULTS_DIR,
) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    path = results_dir / f"{_timestamp()}_{case_id}_cli.stream.jsonl"
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return path


def run_claude_prompt(
    prompt: str,
    *,
    case_id: str,
    mcp_config_path: Path,
    claude_cli: str | None = None,
    max_turns: int = 8,
    model: str | None = None,
    cwd: Path | None = None,
    timeout: float | None = 600.0,
    save_stream_log: bool = True,
    results_dir: Path = RESULTS_DIR,
) -> ClaudeRunResult:
    cmd = build_claude_command(
        prompt,
        mcp_config_path=mcp_config_path,
        claude_cli=claude_cli,
        max_turns=max_turns,
        model=model,
    )
    completed = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else None,
        timeout=timeout,
        check=False,
        # IS_SANDBOX=1 lets the CLI accept --dangerously-skip-permissions when
        # the eval runs as root (e.g. inside the CI docker container), where it
        # otherwise refuses to start.
        env={**os.environ, "IS_SANDBOX": "1"},
    )
    lines = completed.stdout.splitlines()
    events, trace = parse_stream_json_lines(lines)
    log_path = None
    if save_stream_log:
        log_path = write_stream_log(case_id, lines, results_dir=results_dir)
    return ClaudeRunResult(
        command=cmd,
        exit_code=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
        events=events,
        trace=trace,
        stream_log_path=log_path,
    )

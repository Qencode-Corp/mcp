"""L4 prerequisite checks before a Claude CLI eval run."""

from __future__ import annotations

import os
import socket
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STACK_URL = "http://127.0.0.1:8080"
DEFAULT_CASE_ID = "ts_001"


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str


def _check_imports() -> CheckResult:
    try:
        import yaml  # noqa: F401
    except ImportError as exc:
        return CheckResult("python-deps", False, f"missing pyyaml: {exc}")
    return CheckResult("python-deps", True, "pyyaml OK")


def _check_dataset(case_id: str = DEFAULT_CASE_ID) -> CheckResult:
    from evals._support.dataset import load_case

    try:
        case = load_case(case_id)
    except Exception as exc:
        return CheckResult("dataset", False, str(exc))
    return CheckResult("dataset", True, f"case {case.id} ({case.category})")


def _check_config() -> CheckResult:
    from evals._support.profiles import get_profile

    try:
        profile = get_profile("fake")
    except Exception as exc:
        return CheckResult("config", False, str(exc))
    return CheckResult("config", True, f"profile fake -> {profile.mcp_url}")


def _check_qa_fixtures() -> CheckResult:
    manifest = REPO_ROOT / "evals" / "fixtures" / "qa" / "manifest.json"
    if manifest.is_file():
        return CheckResult("qa-fixtures", True, "evals/fixtures/qa present (realistic fake)")
    return CheckResult(
        "qa-fixtures",
        True,
        "optional: no QA fixtures — synthetic FakeQencode only",
    )


def _check_claude_cli() -> CheckResult:
    from evals._support.claude_cli import resolve_claude_cli

    try:
        path = resolve_claude_cli()
    except FileNotFoundError as exc:
        return CheckResult("claude-cli", False, str(exc))
    return CheckResult("claude-cli", True, path)


def _check_anthropic_auth() -> CheckResult:
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip():
        return CheckResult("anthropic-auth", True, "CLAUDE_CODE_OAUTH_TOKEN set")
    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return CheckResult("anthropic-auth", True, "ANTHROPIC_API_KEY set")
    return CheckResult(
        "anthropic-auth",
        False,
        "set CLAUDE_CODE_OAUTH_TOKEN (claude setup-token) or ANTHROPIC_API_KEY",
    )


def _check_venv_python() -> CheckResult:
    from evals._support.python_bin import repo_python, using_repo_venv

    venv_py = repo_python()
    if Path(venv_py).is_file() and not using_repo_venv():
        return CheckResult(
            "python-venv",
            True,
            f"l4.py on {sys.executable}; stack/cli will use {venv_py}",
        )
    return CheckResult("python-venv", True, sys.executable)


def _port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


def _check_stack(stack_url: str = DEFAULT_STACK_URL) -> CheckResult:
    health = f"{stack_url.rstrip('/')}/eval/health"
    try:
        response = httpx.get(health, timeout=2.0)
        if response.status_code == 200 and response.json().get("ok"):
            body = response.json()
            return CheckResult(
                "fake-stack",
                True,
                f"already running ({body.get('fixtures', '?')} fixtures, "
                f"{body.get('jobs', 0)} jobs)",
            )
    except Exception:
        pass

    host = "127.0.0.1"
    port = 8080
    if _port_open(host, port):
        return CheckResult(
            "fake-stack",
            False,
            f"port {port} in use but /eval/health not OK — free the port or fix the stack",
        )
    return CheckResult(
        "fake-stack",
        True,
        "port 8080 free - l4 run will start serve_fake_stack.py",
    )


def run_doctor(
    *,
    case_id: str = DEFAULT_CASE_ID,
    stack_url: str = DEFAULT_STACK_URL,
    require_claude: bool = True,
) -> list[CheckResult]:
    checks = [
        _check_imports(),
        _check_venv_python(),
        _check_config(),
        _check_dataset(case_id),
        _check_qa_fixtures(),
        _check_stack(stack_url),
    ]
    if require_claude:
        checks.extend([_check_claude_cli(), _check_anthropic_auth()])
    return checks


def doctor_ok(checks: list[CheckResult], *, for_llm_run: bool = False) -> bool:
    required = {"python-deps", "config", "dataset"}
    if for_llm_run:
        required |= {"claude-cli", "anthropic-auth", "fake-stack"}
    for check in checks:
        if check.name in required and not check.ok:
            return False
    # fake-stack: ok if already running OR port free (both have ok=True)
    stack = next(c for c in checks if c.name == "fake-stack")
    if for_llm_run and "not OK" in stack.detail:
        return False
    if for_llm_run:
        claude = next(c for c in checks if c.name == "claude-cli")
        auth = next(c for c in checks if c.name == "anthropic-auth")
        return claude.ok and auth.ok and stack.ok
    return all(c.ok for c in checks if c.name in required)


def format_doctor_report(checks: list[CheckResult]) -> str:
    lines = ["L4 doctor", "========="]
    for check in checks:
        mark = "OK" if check.ok else "FAIL"
        lines.append(f"  [{mark}] {check.name}: {check.detail}")
    return "\n".join(lines)

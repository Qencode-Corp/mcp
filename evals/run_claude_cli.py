#!/usr/bin/env python
"""Run one L4 eval case through Claude Code CLI (MCP client on the runner).

The eval harness never installs anything on the MCP server. It connects over HTTPS
like a normal Claude Code user (``--profile qa`` / ``prod``), or to a local fake
stack on the CI runner (``--profile fake``).

Anthropic auth (headless CI): one-time ``claude setup-token`` → Jenkins credential
``claude-code-oauth-token`` (``CLAUDE_CODE_OAUTH_TOKEN`` env var).

Qencode MCP auth (remote): pre-provisioned bearer in ``EVAL_MCP_BEARER`` (AS ticket).

Examples::

    python evals/run_claude_cli.py --case ts_001 --dry-run
    python evals/run_claude_cli.py --case ts_001 --profile fake
    python evals/run_claude_cli.py --case ts_001 --profile qa
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tests._support.env import install_test_env  # noqa: E402

install_test_env()

from evals._support.eval_auth import configure_shared_eval_as  # noqa: E402

configure_shared_eval_as()

import httpx  # noqa: E402

from evals._support.claude_cli import (  # noqa: E402
    build_claude_command,
    run_claude_prompt,
)
from evals._support.dataset import list_case_ids, load_case  # noqa: E402
from evals._support.fake_stack import seed_fake_stack  # noqa: E402
from evals._support.mcp_local import DEFAULT_MCP_CONFIG_PATH, ensure_mcp_config  # noqa: E402
from evals._support.profiles import (  # noqa: E402
    EvalProfile,
    default_profile_name,
    get_profile,
    list_profiles,
    resolve_bearer,
)
from evals._support.runner import format_summary, run_case  # noqa: E402
from evals._support.trace import ideal_trace_from_case  # noqa: E402


def _check_stack_health(stack_url: str) -> None:
    response = httpx.get(f"{stack_url.rstrip('/')}/eval/health", timeout=5.0)
    response.raise_for_status()
    body = response.json()
    if not body.get("ok"):
        raise RuntimeError(f"fake stack unhealthy: {body!r}")


def _prepare_mcp_config(profile: EvalProfile, path: Path) -> tuple[Path, str]:
    bearer = resolve_bearer(profile)
    mcp_path = ensure_mcp_config(
        mcp_url=profile.mcp_url,
        bearer_token=bearer,
        server_name=profile.server_name,
        extra_headers=profile.extra_headers or None,
        path=path,
    )
    return mcp_path, bearer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run L4 eval via Claude Code CLI")
    parser.add_argument("--list", action="store_true", help="List dataset case ids")
    parser.add_argument("--list-profiles", action="store_true", help="List eval profiles")
    parser.add_argument("--case", metavar="ID", help="Case id (e.g. ts_001)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print prompt/command; score ideal trace (no claude subprocess)",
    )
    parser.add_argument(
        "--profile",
        default=os.environ.get("EVAL_PROFILE", default_profile_name()),
        help="Target from evals/config.yaml (fake | qa | prod)",
    )
    parser.add_argument(
        "--fake",
        action="store_true",
        help="Alias for --profile fake",
    )
    parser.add_argument(
        "--mcp-config",
        type=Path,
        default=DEFAULT_MCP_CONFIG_PATH,
        help="Path for generated MCP config JSON",
    )
    parser.add_argument("--max-turns", type=int, default=8)
    parser.add_argument("--model", default=os.environ.get("EVAL_CLAUDE_MODEL"))
    parser.add_argument("--claude-cli", default=os.environ.get("CLAUDE_CLI"))
    parser.add_argument("--no-seed", action="store_true")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)

    if args.list:
        for case_id in list_case_ids():
            print(case_id)
        return 0

    if args.list_profiles:
        for name in list_profiles():
            profile = get_profile(name)
            print(f"{name}: {profile.description}")
        return 0

    if not args.case:
        parser.error("--case ID is required (or use --list)")

    profile_name = "fake" if args.fake else args.profile
    profile = get_profile(profile_name)
    case = load_case(args.case)

    if args.dry_run:
        print(f"case={case.id} profile={profile.name} category={case.category}")
        print(f"mcp_url={profile.mcp_url}")
        print(f"prompt:\n{case.prompt}\n")
        try:
            mcp_path, _token = _prepare_mcp_config(profile, args.mcp_config)
            cmd = build_claude_command(
                case.prompt,
                mcp_config_path=mcp_path,
                claude_cli=args.claude_cli,
                max_turns=args.max_turns,
                model=args.model,
            )
            print("claude command:")
            print(" ".join(cmd))
        except (FileNotFoundError, ValueError) as exc:
            print(f"setup: {exc}")
        result = run_case(
            case.id,
            trace=ideal_trace_from_case(case),
            dry_run=True,
            stack_url=profile.stack_url,
            seed=False,
            write=not args.no_write,
            extra_meta={"profile": profile.name, "mcp_url": profile.mcp_url},
        )
        print(format_summary(result))
        return 0 if result.score.passed else 1

    seed_result = None
    if profile.is_local_fake:
        assert profile.stack_url is not None
        try:
            _check_stack_health(profile.stack_url)
        except Exception as exc:
            print(
                f"error: fake stack not reachable at {profile.stack_url}: {exc}",
                file=sys.stderr,
            )
            print("Start: python evals/serve_fake_stack.py", file=sys.stderr)
            return 1
        if not args.no_seed and case.fake_setup and profile.seed:
            seed_result = seed_fake_stack(profile.stack_url, case.fake_setup)
    elif case.fake_setup and not args.no_seed:
        print(
            f"note: profile {profile.name!r} skips fake_setup seed "
            "(remote MCP — use fake-only cases or pre-provisioned QA jobs)",
            file=sys.stderr,
        )

    try:
        mcp_path, bearer = _prepare_mcp_config(profile, args.mcp_config)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"profile={profile.name} mcp={profile.mcp_url}")
    print(f"mcp config: {mcp_path}")
    if seed_result:
        print(f"seed: {seed_result.job_tokens}")

    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") and not os.environ.get("ANTHROPIC_API_KEY"):
        print(
            "note: set CLAUDE_CODE_OAUTH_TOKEN (claude setup-token) or ANTHROPIC_API_KEY",
            file=sys.stderr,
        )

    try:
        claude = run_claude_prompt(
            case.prompt,
            case_id=case.id,
            mcp_config_path=mcp_path,
            claude_cli=args.claude_cli,
            max_turns=args.max_turns,
            model=args.model,
            cwd=_REPO_ROOT,
        )
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired:
        print("error: claude CLI timed out", file=sys.stderr)
        return 1

    result = run_case(
        case.id,
        trace=claude.trace,
        dry_run=False,
        stack_url=profile.stack_url,
        seed=False,
        write=not args.no_write,
        report_suffix="cli",
        extra_meta={
            "runner": "claude_cli",
            "profile": profile.name,
            "mcp_url": profile.mcp_url,
            "mcp_config": str(mcp_path),
            "bearer_token_prefix": bearer[:12] + "...",
            "claude_exit_code": claude.exit_code,
            "claude_command": claude.command,
            "stream_log": str(claude.stream_log_path) if claude.stream_log_path else None,
            "stderr": claude.stderr[-2000:] if claude.stderr else "",
            "seed": {"job_tokens": seed_result.job_tokens} if seed_result else None,
        },
    )
    result.seed = seed_result

    print(format_summary(result))
    if claude.exit_code != 0:
        print(f"warning: claude exit code {claude.exit_code}", file=sys.stderr)
    if claude.stream_log_path:
        print(f"stream log: {claude.stream_log_path}")
    return 0 if result.score.passed and claude.exit_code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

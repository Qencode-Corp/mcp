#!/usr/bin/env python3
"""L4 agent eval entry point (LLM + local fake MCP only).

Usage::

    python scripts/l4.py doctor
    python scripts/l4.py dry-run [--case ts_001 | --all]
    python scripts/l4.py run [--case ts_001 | --all]

``run`` starts ``evals/serve_fake_stack.py`` if port 8080 is not already healthy,
seeds the case via ``/eval/seed``, invokes Claude CLI, writes ``evals/results/``.

Requires (for ``run``):

    npm install -g @anthropic-ai/claude-code
    claude setup-token   → set CLAUDE_CODE_OAUTH_TOKEN in the environment

L2/L3 pytest suites are separate — see ``tests/README.md``.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests._support.env import install_test_env  # noqa: E402

install_test_env()

from evals._support.eval_auth import configure_shared_eval_as  # noqa: E402

configure_shared_eval_as()

from evals._support.dataset import list_case_ids  # noqa: E402
from evals._support.l4_doctor import (  # noqa: E402
    DEFAULT_CASE_ID,
    doctor_ok,
    format_doctor_report,
    run_doctor,
)
from evals._support.l4_stack import ManagedFakeStack  # noqa: E402
from evals._support.mcp_local import ensure_mcp_config  # noqa: E402
from evals._support.profiles import get_profile, resolve_bearer  # noqa: E402
from evals._support.python_bin import repo_python  # noqa: E402
from evals._support.trials import EVAL_MODES  # noqa: E402


def _python() -> str:
    return repo_python()


def _resolve_case_ids(args: argparse.Namespace) -> list[str]:
    if getattr(args, "all", False):
        return list_case_ids()
    return [args.case]


def _resolve_max_turns(args: argparse.Namespace) -> int:
    if args.max_turns is not None:
        return args.max_turns
    return 12 if getattr(args, "all", False) else 8


def cmd_doctor(args: argparse.Namespace) -> int:
    checks = run_doctor(case_id=args.case, require_claude=not args.no_claude)
    print(format_doctor_report(checks))
    if args.for_run and not doctor_ok(checks, for_llm_run=True):
        return 1
    if not doctor_ok(checks, for_llm_run=False):
        return 1
    return 0


def cmd_dry_run(args: argparse.Namespace) -> int:
    py = _python()
    eval_script = str(REPO_ROOT / "evals" / "run_eval.py")
    cli_script = str(REPO_ROOT / "evals" / "run_claude_cli.py")
    case_ids = _resolve_case_ids(args)
    rc = 0
    for case_id in case_ids:
        steps = [
            [py, eval_script, "--case", case_id, "--dry-run", "--no-seed"],
            [py, cli_script, "--case", case_id, "--dry-run"],
        ]
        for cmd in steps:
            print(f"\n>>> {' '.join(cmd)}\n")
            result = subprocess.run(cmd, cwd=str(REPO_ROOT), check=False)
            rc = rc or result.returncode
    return rc


def cmd_run(args: argparse.Namespace) -> int:
    case_ids = _resolve_case_ids(args)
    checks = run_doctor(case_id=case_ids[0], require_claude=True)
    print(format_doctor_report(checks))
    if not doctor_ok(checks, for_llm_run=True):
        print("\nFix the FAIL items above before `l4 run`.", file=sys.stderr)
        return 1

    py = _python()
    cli_script = str(REPO_ROOT / "evals" / "run_claude_cli.py")
    max_turns = _resolve_max_turns(args)
    profile = get_profile("fake")
    bearer = resolve_bearer(profile)

    failed: list[str] = []
    print(f"\n>>> running {len(case_ids)} case(s): {', '.join(case_ids)}")
    print("\n>>> starting fake stack (if needed) …")
    with ManagedFakeStack(
        spawn_if_needed=not args.no_spawn,
        bearer_token=bearer,
        mcp_url=profile.mcp_url,
        stack_url=profile.stack_url or "http://127.0.0.1:8080",
    ):
        for case_id in case_ids:
            cmd = [
                py,
                cli_script,
                "--case",
                case_id,
                "--profile",
                "fake",
                "--max-turns",
                str(max_turns),
            ]
            if args.model:
                cmd.extend(["--model", args.model])
            print(f"\n>>> {' '.join(cmd)}\n")
            result = subprocess.run(cmd, cwd=str(REPO_ROOT), check=False)
            if result.returncode != 0:
                failed.append(case_id)

    if failed:
        print(f"\nFAILED cases: {', '.join(failed)}", file=sys.stderr)
        return 1
    print(f"\nAll {len(case_ids)} case(s) passed.")
    return 0


def _resolve_models(args: argparse.Namespace) -> list[str | None]:
    raw = args.models or os.environ.get("EVAL_CLAUDE_MODELS") or ""
    models = [m.strip() for m in raw.split(",") if m.strip()]
    if models:
        return list(models)
    single = getattr(args, "model", None) or os.environ.get("EVAL_CLAUDE_MODEL")
    return [single or None]


def cmd_eval(args: argparse.Namespace) -> int:
    """Phase 4 statistical run: N adaptive trials per case + pass-rate gates."""
    from evals._support.eval_suite import format_suite_report, run_suite

    case_ids = None if args.all else [args.case]
    doctor_case = case_ids[0] if case_ids else DEFAULT_CASE_ID
    checks = run_doctor(case_id=doctor_case, require_claude=True)
    print(format_doctor_report(checks))
    if not doctor_ok(checks, for_llm_run=True):
        print("\nFix the FAIL items above before `l4 eval`.", file=sys.stderr)
        return 1

    profile = get_profile("fake")
    bearer = resolve_bearer(profile)
    models = _resolve_models(args)
    max_turns = args.max_turns if args.max_turns is not None else 12

    if args.mode == "prerelease" and models == [None]:
        print(
            "note: prerelease model matrix not configured; running the CLI default "
            "model only. Set --models or EVAL_CLAUDE_MODELS for the full matrix.",
            file=sys.stderr,
        )

    mcp_path = ensure_mcp_config(
        mcp_url=profile.mcp_url,
        bearer_token=bearer,
        server_name=profile.server_name,
        extra_headers=profile.extra_headers or None,
    )

    print(f"\n>>> L4 eval suite: mode={args.mode} models={models}")
    print(">>> starting fake stack (if needed) …")

    def _on_case(agg: object) -> None:
        a = agg  # CaseAggregate
        gate = "OK" if a.gate_passed else ("HARD-FAIL" if a.hard_gate else "FAIL")
        print(
            f"  [{gate}] {a.case_id} ({a.category}) "
            f"{a.successes}/{a.trials} model={a.model or 'default'}"
        )

    with ManagedFakeStack(
        spawn_if_needed=not args.no_spawn,
        bearer_token=bearer,
        mcp_url=profile.mcp_url,
        stack_url=profile.stack_url or "http://127.0.0.1:8080",
    ):
        report = run_suite(
            mode=args.mode,
            case_ids=case_ids,
            profile=profile,
            mcp_config_path=mcp_path,
            models=models,
            max_turns=max_turns,
            cwd=REPO_ROOT,
            on_case=_on_case,
        )

    print("\n" + format_suite_report(report))
    return 0 if report.gate_passed else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L4 LLM eval (local fake MCP)")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="Check prerequisites")
    doctor.add_argument("--case", default=DEFAULT_CASE_ID)
    doctor.add_argument("--no-claude", action="store_true", help="Skip Claude CLI / auth checks")
    doctor.add_argument("--for-run", action="store_true", help="Exit 1 unless ready for `run`")
    doctor.set_defaults(func=cmd_doctor)

    dry = sub.add_parser("dry-run", help="Scorers + command preview (no LLM, no stack)")
    dry.add_argument("--case", default=DEFAULT_CASE_ID)
    dry.add_argument("--all", action="store_true", help="Dry-run every dataset case")
    dry.set_defaults(func=cmd_dry_run)

    run = sub.add_parser("run", help="Full LLM eval (fake stack + Claude CLI)")
    run.add_argument("--case", default=DEFAULT_CASE_ID)
    run.add_argument("--all", action="store_true", help="Run every dataset case")
    run.add_argument("--no-spawn", action="store_true", help="Require serve_fake_stack already up")
    run.add_argument("--max-turns", type=int, default=None)
    run.add_argument("--model", default=None)
    run.set_defaults(func=cmd_run)

    ev = sub.add_parser(
        "eval",
        help="Phase 4 statistical run (N adaptive trials + pass-rate gates)",
    )
    ev.add_argument(
        "--mode",
        choices=list(EVAL_MODES),
        default="weekly",
        help="smoke (N=3) | weekly (adaptive ~70) | prerelease (full + matrix)",
    )
    ev.add_argument("--case", default=DEFAULT_CASE_ID)
    ev.add_argument("--all", action="store_true", help="Evaluate every dataset case")
    ev.add_argument("--no-spawn", action="store_true", help="Require serve_fake_stack already up")
    ev.add_argument("--max-turns", type=int, default=None)
    ev.add_argument("--model", default=None, help="Single model override")
    ev.add_argument(
        "--models",
        default=None,
        help="Comma-separated model slugs for the matrix (overrides --model)",
    )
    ev.set_defaults(func=cmd_eval)

    args = parser.parse_args(argv)
    if not getattr(args, "model", None):
        args.model = os.environ.get("EVAL_CLAUDE_MODEL") or None
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

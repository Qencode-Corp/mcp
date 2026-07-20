#!/usr/bin/env python3
"""L3 janitor — report (and where possible release) ``qa-*``-tagged artefacts.

Phase 2 §"Prerequisites" calls for a nightly cron that deletes anything
matching our ``qa-<sha>-<test>-<uuid>`` resource prefix older than 24h.
The Qencode v1 API has no ``DELETE /v1/job`` / ``cancel`` endpoint
(confirmed against ``docs.qencode.com/api-reference/transcoding`` and
``src/qencode_mcp/docs/schema-index.json``), so "delete" here is the
strongest available approximation:

* **Default-storage outputs** (the ones our two E2E tests rely on) are
  garbage-collected by Qencode after ~24h on their own; the janitor
  doesn't need to touch them.
* **Submit-only happy-path tests** finish on api-qa's own clock; the
  janitor's job is to *surface* them so the operator (or a future
  Qencode admin endpoint) can purge them.

The script has three modes:

* ``--report-only`` (CI default) — read the in-process ledger printed by
  ``pytest_terminal_summary`` (``tests/integration/_support/call_context.py
  ::RECORDED_JOBS``) and re-print it as a portable section the CI log
  archive can grep for jobs from a specific commit/test. Never makes any
  network call, never fails the workflow.
* ``--list-portal`` (nightly cron) — call portal-qa to derive a session
  token, then hit the Qencode status endpoint for every leftover token
  this checkout can find, marking which are completed (=auto-expired
  outputs, no action needed) vs still-running (=needs operator follow-up).
* ``--prune-portal`` — placeholder for the day Qencode ships a delete
  endpoint. Today it exits non-zero with a message explaining why.

Exit codes:
    0  report (or list) produced cleanly.
    2  remote enumeration failed (network / portal down). Never fails on
       "no leftovers to report".
    3  ``--prune-portal`` invoked while Qencode still has no cancel API.

Designed to be safe to run on every push: if there are no jobs to
report it prints "nothing recorded" and exits 0, so a CI ``if: always()``
teardown step never reddens the workflow on a clean run.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# Force UTF-8 stdout where Python defaults to a narrower codepage
# (mostly cp1251/cp866 on Windows). Safe to ignore failures.
try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
LEDGER_GLOB = "l3-jobs-*.log"  # written by call_context if L3_JOB_LEDGER is set
# Same regex shape as ``_support/naming.py::payload_tag`` produces. The prefix
# is profile-driven (``qa`` on QA, ``prodtest`` on prod); match both so a single
# janitor run can sweep leftovers from either profile.
# Loose enough to match older runs (where the short sha may have been
# the literal "local"), tight enough to refuse arbitrary user payloads.
PAYLOAD_TAG_RE = re.compile(r"^(?:qa|prodtest)-[a-z0-9]{1,40}-[a-z0-9-]{1,32}-[0-9a-f]{8}$")


# ---------------------------------------------------------------------------
# Pretty output (mirrors scripts/integration.py + l3_seed.py)
# ---------------------------------------------------------------------------

_TTY = sys.stdout.isatty()
_C = {
    "red":    "\033[31m" if _TTY else "",
    "green":  "\033[32m" if _TTY else "",
    "yellow": "\033[33m" if _TTY else "",
    "blue":   "\033[34m" if _TTY else "",
    "dim":    "\033[2m"  if _TTY else "",
    "reset":  "\033[0m"  if _TTY else "",
}


def _line(tag: str, color: str, msg: str) -> None:
    print(f"  {_C[color]}[{tag}]{_C['reset']} {msg}")


def ok(msg: str) -> None: _line(" OK ", "green", msg)
def fail(msg: str) -> None: _line("FAIL", "red", msg)
def warn(msg: str) -> None: _line("WARN", "yellow", msg)


def info(msg: str) -> None:
    print(f"{_C['blue']}==>{_C['reset']} {msg}")


def hint(msg: str) -> None:
    print(f"  {_C['dim']}{msg}{_C['reset']}")


# ---------------------------------------------------------------------------
# Ledger reading
# ---------------------------------------------------------------------------


def _ledger_paths() -> list[Path]:
    """Return on-disk job ledgers, newest first.

    The runtime ledger (``RECORDED_JOBS``) only lives in the pytest
    process; we re-discover it from artefacts on disk so the janitor
    works when invoked from a separate ``if: always()`` CI step that
    has no Python object visibility into the prior pytest run.

    Today we look at any ``l3-jobs-*.log`` next to the integration
    report. Future: tests can dump JSON into ``$L3_JOB_LEDGER_DIR``.
    """
    candidates = [REPO_ROOT, REPO_ROOT / "artifacts", Path.cwd()]
    seen: set[Path] = set()
    out: list[Path] = []
    for root in candidates:
        if not root.is_dir():
            continue
        for p in sorted(root.glob(LEDGER_GLOB), reverse=True):
            if p.resolve() in seen:
                continue
            seen.add(p.resolve())
            out.append(p)
    return out


def _parse_ledger(path: Path) -> list[dict[str, str]]:
    """Best-effort parse of a single ``l3-jobs-*.log`` file.

    Format mirrors the pytest_terminal_summary output:
    ``  <task_token>  <tool>  <payload>``. Lines that don't match are
    skipped silently — the janitor must never crash on a malformed
    ledger.
    """
    rows: list[dict[str, str]] = []
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            cols = raw.strip().split(None, 2)
            if len(cols) < 2:
                continue
            task_token = cols[0]
            tool = cols[1]
            payload = cols[2] if len(cols) >= 3 else ""
            if task_token in {"task_token", "-" * len(task_token)}:
                continue
            rows.append({"task_token": task_token, "tool": tool, "payload": payload})
    except OSError as e:
        warn(f"could not read ledger {path}: {e}")
    return rows


# ---------------------------------------------------------------------------
# Modes
# ---------------------------------------------------------------------------


def report_only() -> int:
    """Print every ``qa-*`` artefact this checkout knows about.

    Always exits 0 — a clean run with no artefacts is the success case,
    not a failure (``if: always()`` teardown must not paint the
    workflow red just because the suite was healthy).
    """
    info("L3 janitor — report mode (no network calls)")

    paths = _ledger_paths()
    if not paths:
        ok("no on-disk ledger found (l3-jobs-*.log) — nothing to report")
        hint(
            "this is normal for runs that completed cleanly without "
            "dumping the ledger. Pytest's terminal summary already lists "
            "the task_tokens; see the pytest log for this run."
        )
        return 0

    total = 0
    for path in paths:
        rows = _parse_ledger(path)
        if not rows:
            continue
        info(f"ledger {path.name}: {len(rows)} job(s)")
        print(f"  {'task_token':<34}  {'tool':<18}  payload")
        print(f"  {'-' * 34}  {'-' * 18}  {'-' * 40}")
        for row in rows:
            marker = "" if PAYLOAD_TAG_RE.match(row["payload"]) else "  (untagged!)"
            print(
                f"  {row['task_token']:<34}  {row['tool']:<18}  "
                f"{row['payload']}{marker}"
            )
        total += len(rows)
        print()

    if total == 0:
        ok("ledgers found but contain no job rows — nothing to report")
        return 0

    ok(f"reported {total} job(s) across {len(paths)} ledger(s)")
    hint(
        "Qencode v1 has no cancel/delete API — these jobs run to "
        "completion on api-qa's own clock. Default-storage outputs "
        "(the only kind our e2e tests use) auto-expire after ~24h."
    )
    return 0


def list_portal() -> int:
    """Enumerate leftover ``qa-*`` jobs against portal-qa + api-qa.

    Loads the L3 env the same way ``scripts/integration.py`` does, so
    a Jenkins cron (or manual job) can call this with the same secret/var
    set the L3 stage uses.

    Exits 2 on portal / api-qa failure (so the cron alerts), 0 when the
    enumeration completes — regardless of whether leftovers were found.
    """
    info("L3 janitor — portal enumeration mode")

    paths = _ledger_paths()
    rows: list[dict[str, str]] = []
    for path in paths:
        rows.extend(_parse_ledger(path))
    if not rows:
        ok("no ledger entries to look up against portal-qa")
        return 0

    try:
        sys.path.insert(0, str(REPO_ROOT / "src"))
        import asyncio

        from qencode_mcp import bridge as bridge_mod  # noqa: PLC0415
        from qencode_mcp.client import QencodeClient  # noqa: PLC0415
        from qencode_mcp.config import config as live_config  # noqa: PLC0415
        from qencode_mcp.keys import load_signing_key  # noqa: PLC0415
    except Exception as e:
        fail(f"could not import qencode_mcp ({e}); is the package installed?")
        return 2

    required = (
        "L3_RESOURCE_URL",
        "L3_PORTAL_DERIVE_URL",
        "L3_QENCODE_API_BASE",
        "L3_USER_SUB",
        "L3_PROJECT_ID",
    )
    missing = [v for v in required if not os.environ.get(v)]
    if missing:
        fail(f"missing env: {', '.join(missing)} — run `integration.py qa doctor`")
        return 2

    pem = os.environ.get("L3_MCP_RS_PRIVATE_KEY_PEM")
    if not pem:
        pem_path = os.environ.get("L3_MCP_RS_PRIVATE_KEY_PEM_FILE", "")
        if not pem_path:
            fail("neither L3_MCP_RS_PRIVATE_KEY_PEM nor *_FILE is set")
            return 2
        pem_full = Path(pem_path).expanduser()
        if not pem_full.is_absolute():
            pem_full = REPO_ROOT / pem_full
        try:
            pem = pem_full.read_text()
        except OSError as e:
            fail(f"could not read PEM at {pem_full}: {e}")
            return 2

    # Patch live config + bridge the same way the L3 conftest does, so a
    # single derive call works against portal-qa instead of the in-process
    # test stub.
    live_config.RESOURCE_URL = os.environ["L3_RESOURCE_URL"]
    live_config.PORTAL_DERIVE_URL = os.environ["L3_PORTAL_DERIVE_URL"]
    live_config.QENCODE_API_BASE = os.environ["L3_QENCODE_API_BASE"]
    live_config.RS_PRIVATE_KEY_PEM = pem
    bridge_mod._KID, bridge_mod._PEM, bridge_mod._JWK = load_signing_key(pem)
    bridge_mod._session_cache.clear()

    async def _enumerate() -> int:
        try:
            session_token = await bridge_mod.derive_session_token(
                os.environ["L3_USER_SUB"], os.environ["L3_PROJECT_ID"]
            )
        except Exception as e:
            fail(f"derive-session-token failed: {e}")
            return 2

        completed = 0
        in_progress = 0
        unknown = 0
        async with QencodeClient() as client:
            for row in rows:
                try:
                    status = await client.status(session_token, row["task_token"])
                except Exception as e:  # noqa: BLE001 - log + continue
                    warn(f"{row['task_token']}: status lookup failed ({e})")
                    unknown += 1
                    continue
                state = status.get("status") or "<no status>"
                if state in {"completed", "error", "failed"}:
                    completed += 1
                    hint(f"{row['task_token']}: {state} — output auto-expires in ~24h")
                else:
                    in_progress += 1
                    print(f"  {row['task_token']:<34}  state={state}")

        ok(
            f"enumeration done: {completed} terminal, {in_progress} in-flight, "
            f"{unknown} unknown"
        )
        if in_progress:
            hint(
                "in-flight jobs cannot be cancelled via the v1 API — they "
                "will finish on api-qa's own clock and their default-storage "
                "outputs will then auto-expire after ~24h."
            )
        return 0

    return asyncio.run(_enumerate())


def prune_portal() -> int:
    """Placeholder for when Qencode ships a cancel/delete endpoint.

    Today we exit 3 with a clear message: silently no-op-ing would let
    an operator think they're saving cost when they aren't.
    """
    fail(
        "Qencode v1 API has no cancel/delete endpoint — purging is not "
        "possible from this script. Run with --list-portal instead to see "
        "what's leftover; default-storage outputs auto-expire in ~24h."
    )
    hint(
        "When Qencode ships a /v1/cancel (or equivalent), wire it into "
        "QencodeClient and replace this body with the actual call. The "
        "janitor workflow can be flipped from --report-only to --prune-portal "
        "at that point."
    )
    return 3


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="scripts/l3_cleanup.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--report-only",
        action="store_true",
        help="Print every qa-* artefact this checkout knows about. "
             "No network calls. Default for CI teardown.",
    )
    mode.add_argument(
        "--list-portal",
        action="store_true",
        help="Hit portal-qa + api-qa to mark each leftover token as "
             "terminal / in-flight. Requires the same L3_* env as pytest.",
    )
    mode.add_argument(
        "--prune-portal",
        action="store_true",
        help="Placeholder — Qencode has no cancel API today; exits 3.",
    )
    ns = parser.parse_args(argv)

    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    info(f"l3_cleanup — {started}")

    if ns.report_only:
        return report_only()
    if ns.list_portal:
        return list_portal()
    if ns.prune_portal:
        return prune_portal()
    return 1  # unreachable — argparse enforces a mode


if __name__ == "__main__":
    sys.exit(main())

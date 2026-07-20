#!/usr/bin/env python3
"""One-command entry point for the integration (L3) suite.

Usage:
    python scripts/integration.py <profile> <target> [-- extra pytest args]

    profiles:
        qa      — tests/integration/env.qa  + optional env.qa.local overlay
        prod    — tests/integration/env.prod + optional env.prod.local overlay

    targets:
        doctor      validate env/PEM/JWKS/seed; runs no tests
        smoke       2 public-endpoint checks (no portal, no jobs)
        bridge      3 portal-derive checks (no jobs)
        docs        local docs tools (no portal, no jobs)
        storage     Media Storage bucket tools (QA passes; prod fails until deploy)
        cheap       everything that does NOT create jobs
        contract    contract-drift tests (creates 1 job)
        capture     dump QA JSON fixtures to evals/fixtures/qa (creates 1+ jobs)
        jobs        every test that creates jobs (happy + e2e + contract)
        all         full integration suite
        prod-smoke  only the prod /.well-known/jwks endpoint check

Per-machine setup (once):
    1. The qencode-mcp systemd unit on the same host reads
       <repo>/envconf/mcp_rs_key.pem (its MCP_RS_PRIVATE_KEY_PEM_FILE).
       env.qa / env.prod point at the same file deliberately — sharing
       the live deploy key keeps tests and runtime on the same kid,
       and prevents the "renamed the file -> systemd unit crash-loops"
       outage we hit once. envconf/ is gitignored.
    2. (optional) replace seed URLs in tests/integration/_seed/resources.json
       with short public-HTTPS mp4s to unlock job-creating targets. The
       e2e tests use Qencode's built-in 24h default storage and need no
       external S3 bucket.

Everything else (endpoints, sub, project_id, account_id) lives in the
committed env.qa / env.prod files. From then on every run is just:

    python scripts/integration.py qa doctor
    python scripts/integration.py qa cheap

The script never prints secret values; identifiers and PEM bytes are masked.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Force UTF-8 stdout where Python defaults to a narrower codepage
# (mostly cp1251/cp866 on Windows). Safe to ignore failures.
try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
PROFILES = ("qa", "prod")

PYTEST_SELECTORS: dict[str, list[str]] = {
    "smoke": ["tests/integration", "-m", "l3_smoke"],
    "bridge": ["tests/integration/test_bridge_real.py"],
    "docs": ["tests/integration/test_per_tool_happy.py", "-k", "search or fetch"],
    # Media Storage suite (QCD-4422). Runs all storage tests by file path
    # (ignores the l3_full_only marker). Creates a bucket + one object, no
    # transcoding jobs, so it doesn't touch L3_JOB_BUDGET. Passes on QA;
    # fails on prod until derive-storage-access ships there.
    "storage": ["tests/integration/test_storage_real.py"],
    "cheap": ["tests/integration", "-m", "not l3_creates_jobs"],
    "contract": ["tests/integration/contract"],
    # ``not l3_smoke`` here so the smoke gate (run separately, with
    # --exitfirst, before this) isn't re-run inside the main suite.
    # Phase 2 §"Smoke — Suite bails on first failure" is implemented
    # in ``run_with_smoke_gate``: smoke must pass with -x, then the
    # remaining tests run unconditionally.
    "jobs": ["tests/integration", "-m", "l3_creates_jobs and not l3_smoke"],
    "all": ["tests/integration", "-m", "not l3_smoke"],
    "prod-smoke": ["tests/integration/test_prod_smoke.py"],
}

CAPTURE_SCRIPT = REPO_ROOT / "scripts" / "capture_qa_fixtures.py"

ALL_TARGETS = ("doctor", "capture", *PYTEST_SELECTORS)

# Targets that should run the smoke suite (with --exitfirst) BEFORE the
# main selector. If smoke fails, the wrapper aborts the run and does
# NOT create any Qencode jobs (Phase 2 §"Smoke gates the suite"). The
# ``smoke`` target itself runs unchanged — re-gating it would loop.
TARGETS_WITH_SMOKE_GATE = frozenset({"cheap", "contract", "jobs", "all", "capture", "storage"})

# Per-target heads-up shown before pytest starts so the operator knows what
# they're committing to. Numbers are rough but realistic for the current
# QA queue speeds — adjust when tests are added/removed.
TARGET_PROLOGUE: dict[str, dict] = {
    "smoke": {"tests": 2, "jobs": 0, "minutes": "~5s"},
    "bridge": {"tests": 3, "jobs": 0, "minutes": "~3s"},
    "docs": {"tests": 2, "jobs": 0, "minutes": "~1s"},
    # 4 tests: 2 read-only + 2 writes (create bucket, ingest+download
    # round-trip). No transcoding jobs; creates 1 bucket + 1 object.
    "storage": {"tests": 4, "jobs": 0, "minutes": "~30s"},
    "cheap": {"tests": 12, "jobs": 0, "minutes": "~10s"},
    "contract": {"tests": 4, "jobs": 1, "minutes": "1-5 min"},
    "capture": {"tests": 0, "jobs": 1, "minutes": "1-5 min"},
    # 12 selected by -m l3_creates_jobs:
    #   * 2 happy-path submits (transcode_video, start_encode2_raw)
    #   * 2 status/wait readers sharing one baseline job via the
    #     module-scoped ``shared_baseline_job`` fixture (1 job total)
    #   * 2 seed-coverage submits (no-audio, vertical)
    #   * 2 default-storage e2e (dominate wall clock with ~5 min wait_for_job)
    #   * 4 contract-drift tests sharing one job via a module-scoped fixture
    # 7 Qencode jobs in total (was 9 before the shared-baseline refactor;
    # Phase 2 §"Cost containment — cancel jobs after assertion" is not
    # achievable against Qencode v1 — no cancel API — so the realised
    # win is fewer submits). Observed mid-day on api-qa: 7-12 min.
    "jobs": {"tests": 12, "jobs": 7, "minutes": "7-12 min"},
    "all": {"tests": 25, "jobs": 7, "minutes": "8-14 min"},
    "prod-smoke": {"tests": 1, "jobs": 0, "minutes": "~2s"},
}

REQUIRED_FOR_BRIDGE = (
    "L3_RESOURCE_URL",
    "L3_PORTAL_DERIVE_URL",
    "L3_QENCODE_API_BASE",
    "L3_USER_SUB",
    "L3_PROJECT_ID",
    "L3_MCP_RS_PRIVATE_KEY_PEM_FILE",
)

PLACEHOLDER_PATTERNS = (
    re.compile(r"^<.*>$"),
    re.compile(r"^placeholder$", re.IGNORECASE),
    re.compile(r"REPLACE-ME", re.IGNORECASE),
    re.compile(r"^$"),
)


# ---------------------------------------------------------------------------
# Pretty output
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
# Env loading
# ---------------------------------------------------------------------------


def load_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VAL lines. Comments and blanks are skipped.

    Quotes around the value are stripped. We deliberately do not execute the
    file as shell — only literal assignments are honored.
    """
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1]
        out[key] = val
    return out


def resolve_repo_path(value: str) -> Path:
    p = Path(value).expanduser()
    return p if p.is_absolute() else REPO_ROOT / p


def mask(value: str) -> str:
    if not value:
        return "<empty>"
    if len(value) <= 4:
        return "..."
    return f"{value[:4]}..."


def is_placeholder(value: str) -> bool:
    return any(p.match(value) for p in PLACEHOLDER_PATTERNS)


# ---------------------------------------------------------------------------
# Doctor checks
# ---------------------------------------------------------------------------


def check_var(name: str, *, required: bool) -> bool:
    val = os.environ.get(name, "")
    if not val:
        if required:
            fail(f"{name} is empty")
            return False
        warn(f"{name} is empty (optional)")
        return True
    if is_placeholder(val):
        fail(f"{name} still contains placeholder: {val!r}")
        return False
    ok(f"{name} = {mask(val)}")
    return True


def check_pem_readable() -> tuple[bool, Path | None]:
    raw = os.environ.get("L3_MCP_RS_PRIVATE_KEY_PEM_FILE", "")
    if not raw:
        fail("L3_MCP_RS_PRIVATE_KEY_PEM_FILE not set")
        return False, None
    path = resolve_repo_path(raw)
    if not path.is_file():
        fail(f"PEM not found at {path}")
        hint(
            "put the deployed ES256 PEM here (envconf/ is gitignored), "
            "or change L3_MCP_RS_PRIVATE_KEY_PEM_FILE in env.<profile>"
        )
        return False, path
    try:
        path.read_text()
    except OSError as e:
        fail(f"PEM unreadable: {e}")
        return False, path
    ok(f"PEM readable: {path}")
    return True, path


def check_pem_kid_matches_jwks(pem_path: Path) -> bool:
    # Import lazily so `--help` works without project deps installed.
    sys.path.insert(0, str(REPO_ROOT / "src"))
    try:
        from qencode_mcp.keys import load_signing_key
    except Exception as e:
        warn(f"could not import qencode_mcp.keys ({e}); skipping kid check")
        return True

    try:
        local_kid, _, _ = load_signing_key(pem_path.read_text())
    except Exception as e:
        fail(f"could not parse PEM ({pem_path}): {e}")
        return False

    resource_url = os.environ.get("L3_RESOURCE_URL", "").rstrip("/")
    if not resource_url:
        warn("L3_RESOURCE_URL not set; skipping kid check")
        return True
    jwks_url = f"{resource_url}/.well-known/jwks.json"

    try:
        with urllib.request.urlopen(jwks_url, timeout=10) as resp:
            payload = json.load(resp)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        warn(f"could not fetch JWKS at {jwks_url} ({e}); skipping kid check")
        return True

    remote_kids = [k.get("kid", "") for k in payload.get("keys", [])]
    if local_kid in remote_kids:
        ok(f"PEM kid matches JWKS at {jwks_url} ({local_kid})")
        return True
    fail(f"PEM kid {local_kid!r} NOT in JWKS at {jwks_url} (kids there: {remote_kids})")
    hint(
        "this PEM is not the one deployed to "
        f"{resource_url} — portal will reject every signed JWT"
    )
    return False


def check_seed_videos() -> bool:
    """Delegate to scripts/l3_seed.py — HEAD-checks every manifest URL.

    Returns True on success. We import the verifier lazily so a syntax
    error in l3_seed.py doesn't break ``--help`` of this script.
    """
    manifest = REPO_ROOT / "tests/integration/_seed/resources.json"
    if not manifest.is_file():
        warn(f"seed manifest missing: {manifest}")
        return False
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    try:
        from l3_seed import verify_seed_manifest
    except Exception as e:
        warn(f"could not import l3_seed ({e}); skipping HEAD-check")
        return True
    return verify_seed_manifest(manifest, strict=True) == 0


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------


def load_profile(profile: str) -> tuple[Path, Path]:
    env_file = REPO_ROOT / f"tests/integration/env.{profile}"
    overlay = REPO_ROOT / f"tests/integration/env.{profile}.local"
    if not env_file.is_file():
        print(f"error: env file not found: {env_file}", file=sys.stderr)
        sys.exit(2)

    # Precedence (lowest → highest):
    #   1. env.<profile>            (committed defaults)
    #   2. env.<profile>.local      (per-machine overlay)
    #   3. shell environment        (always wins — lets you do
    #      `L3_USER_SUB=... python scripts/integration.py qa bridge`
    #      without editing files)
    merged: dict[str, str] = {}
    for path in (env_file, overlay):
        merged.update(load_env_file(path))
    for k, v in merged.items():
        os.environ.setdefault(k, v)

    os.environ["L3_INTEGRATION"] = "1"
    os.environ.pop("NO_NETWORK", None)
    return env_file, overlay


def run_doctor(profile: str, env_file: Path, overlay: Path) -> int:
    info(f"integration doctor — profile={profile}")
    print(f"  env file:          {env_file}")
    if overlay.is_file():
        print(f"  env local overlay: {overlay} (loaded)")
    else:
        print(f"  env local overlay: {overlay} (not present — ok)")

    def _section(title: str) -> None:
        print(f"\n  --- {title} " + "-" * max(0, 56 - len(title)))

    fails = 0
    _section("required for target=smoke")
    if not check_var("L3_RESOURCE_URL", required=True):
        fails += 1

    _section("required for target=bridge/cheap/jobs/all")
    for v in ("L3_PORTAL_DERIVE_URL", "L3_QENCODE_API_BASE", "L3_AS_ISSUER",
              "L3_USER_SUB", "L3_PROJECT_ID"):
        if not check_var(v, required=True):
            fails += 1
    check_var("L3_ACCOUNT_ID", required=False)

    _section("PEM (the load-bearing one)")
    ok_pem, pem_path = check_pem_readable()
    if not ok_pem:
        fails += 1
    elif pem_path is not None and not check_pem_kid_matches_jwks(pem_path):
        fails += 1

    _section("seed manifest")
    if not check_seed_videos():
        fails += 1

    _section("optional")
    check_var("L3_JOB_BUDGET", required=False)

    if profile == "prod":
        _section("prod-only")
        if not check_var("L3_PROD_URL", required=True):
            fails += 1

    print()
    if fails == 0:
        ok(f"doctor: ready — try 'python scripts/integration.py {profile} smoke' next")
        return 0
    fail(f"doctor: {fails} problem(s) — fix the lines above before running tests")
    return 1


def preflight(target: str) -> None:
    if target in ("smoke", "prod-smoke", "docs"):
        return
    missing: list[str] = []
    for v in REQUIRED_FOR_BRIDGE:
        if not os.environ.get(v) or is_placeholder(os.environ[v]):
            missing.append(v)
    if missing:
        for v in missing:
            fail(f"{v} missing or placeholder — run 'doctor' for details")
        sys.exit(2)
    pem_path = resolve_repo_path(os.environ["L3_MCP_RS_PRIVATE_KEY_PEM_FILE"])
    if not pem_path.is_file():
        fail(f"PEM not found at {pem_path}")
        sys.exit(2)
    # For job-creating targets, fail fast if a seed URL is broken — it's
    # cheaper to abort here than to discover it after 6 minutes of
    # pytest collection + bridge setup.
    if target in ("contract", "jobs", "all", "capture", "storage") and not check_seed_videos():
        fail("seed verification failed — run 'doctor' for details")
        sys.exit(2)
    ok("env looks sane — running pytest")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def parse_argv(argv: list[str]) -> tuple[str, str, int, Path | None, list[str]]:
    parser = argparse.ArgumentParser(
        prog="scripts/integration.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("target", choices=ALL_TARGETS)
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        metavar="N",
        help=(
            "Run the selected target N times back-to-back (default: 1). "
            "Each iteration writes a JUnit XML to --junit-dir (defaults to "
            "`./flake-runs/<target>/`); scripts/flake_stats.py aggregates "
            "those files into a per-test pass/fail rate. Used pre-release "
            "to verify Phase 2 §'Flake rate <1%%'. Requires N >= 1; the "
            "smoke gate is run ONCE up front, not per iteration."
        ),
    )
    parser.add_argument(
        "--junit-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help=(
            "Where to drop the per-iteration JUnit XML files when --repeat "
            "> 1. Defaults to `./flake-runs/<target>/`. The directory is "
            "created if missing; existing files are NOT cleaned up so a "
            "second run accumulates more data (delete the directory by "
            "hand to reset)."
        ),
    )

    # Manual split at the `--` boundary BEFORE argparse. Using
    # ``nargs=argparse.REMAINDER`` for pytest passthrough was the
    # obvious thing, but REMAINDER greedily eats every token after
    # the positionals — including our own ``--repeat`` / ``--junit-dir``
    # flags, sending them to pytest where they crash with
    # "unrecognized arguments". Splitting on ``--`` first and using
    # ``parse_known_args`` on the wrapper side gives us:
    #
    # * ``qa cheap``                               → ns.repeat=1, extras=[]
    # * ``qa cheap --repeat 5``                    → ns.repeat=5, extras=[]
    # * ``qa cheap -- -k name``                    → extras=["-k", "name"]
    # * ``qa cheap --repeat 5 -- -k name``         → ns.repeat=5, extras=["-k", "name"]
    # * ``qa bridge -v``  (legacy, no ``--``)      → extras=["-v"]
    #
    # The legacy "no ``--`` separator" form survives because
    # ``parse_known_args`` happily puts unknown flags into the extras
    # bucket; only our own declared flags are pulled out.
    if "--" in argv:
        sep = argv.index("--")
        wrapper_argv, after_sep = argv[:sep], argv[sep + 1 :]
    else:
        wrapper_argv, after_sep = argv, []

    ns, unknown = parser.parse_known_args(wrapper_argv)
    if ns.repeat < 1:
        parser.error("--repeat must be >= 1")
    extras = [*unknown, *after_sep]
    return ns.profile, ns.target, ns.repeat, ns.junit_dir, extras


def _print_prologue(profile: str, target: str) -> None:
    """Tell the operator what they're about to commit to before pytest spins up.

    The bare `pytest -v` output is silent during long jobs (the only sign
    of progress is a per-test marker after each test finishes), and a
    `wait_for_job` poll can sit there for minutes. Showing a budget+ETA
    line up front prevents the "is it stuck?" panic.
    """
    p = TARGET_PROLOGUE.get(target, {})
    n_tests = p.get("tests", "?")
    n_jobs = p.get("jobs", 0)
    minutes = p.get("minutes", "?")
    info(f"profile={profile}  target={target}")
    hint(f"plan: ~{n_tests} tests, ~{n_jobs} Qencode jobs created, expected duration {minutes}")
    if n_jobs and str(n_jobs) != "0":
        budget = os.environ.get("L3_JOB_BUDGET", "30")
        hint(f"L3_JOB_BUDGET={budget} (set lower in env.<profile>.local for a tighter cap)")
        hint("each `wait_for_job` may sit idle for minutes while QA encodes — that's expected.")


def main(argv: list[str]) -> int:
    profile, target, repeat, junit_dir, extra = parse_argv(argv)
    env_file, overlay = load_profile(profile)

    if target == "doctor":
        return run_doctor(profile, env_file, overlay)

    if target == "capture":
        if profile != "qa":
            fail("capture target is only supported for profile=qa")
            return 2
        _print_prologue(profile, target)
        info("Pre-flight checks for target=capture (profile=qa)")
        preflight(target)
        os.chdir(REPO_ROOT)
        if target in TARGETS_WITH_SMOKE_GATE:
            smoke_cmd = [
                sys.executable, "-m", "pytest", "-v", "--exitfirst",
                "--durations=10", "--tb=short",
                *PYTEST_SELECTORS["smoke"],
            ]
            info("smoke gate: " + " ".join(smoke_cmd))
            rc = subprocess.call(smoke_cmd)
            if rc != 0:
                fail(f"smoke gate failed (pytest exit {rc}); aborting capture")
                return rc
        cap_cmd = [sys.executable, str(CAPTURE_SCRIPT), *extra]
        info("exec: " + " ".join(cap_cmd))
        return subprocess.call(cap_cmd)

    _print_prologue(profile, target)
    if repeat > 1:
        info(
            f"--repeat={repeat}: running the selected target {repeat} times "
            f"back-to-back (smoke gate stays single-shot)"
        )
        hint(
            "expect ~Nx the duration above; "
            "scripts/flake_stats.py reads the JUnit XMLs that fall out"
        )
    info(f"Pre-flight checks for target={target} (profile={profile})")
    preflight(target)

    os.chdir(REPO_ROOT)

    # `--durations=10` adds a "10 slowest tests" summary at the end so it's
    # obvious which step ate the time. `--tb=short` keeps failure tracebacks
    # one screen tall instead of 200 lines deep.
    pytest_extras = ["--durations=10", "--tb=short"]

    # Phase 2 §"Smoke gates the suite": for any job-creating or
    # full-suite target, run the smoke selector first with
    # ``--exitfirst``. If the QA endpoint is wedged we want to know
    # within seconds, before paying for create_task / start_encode2.
    # When --repeat > 1 we deliberately do NOT re-gate per iteration —
    # the second-and-beyond gate failures would be confounded with
    # the very flakes we're trying to measure.
    if target in TARGETS_WITH_SMOKE_GATE:
        smoke_cmd = [
            sys.executable, "-m", "pytest", "-v", "--exitfirst",
            *pytest_extras,
            *PYTEST_SELECTORS["smoke"],
        ]
        info("smoke gate: " + " ".join(smoke_cmd))
        rc = subprocess.call(smoke_cmd)
        if rc != 0:
            fail(
                f"smoke gate failed (pytest exit {rc}); aborting before any "
                f"job-creating test. Run `python scripts/integration.py "
                f"{profile} smoke` to investigate."
            )
            return rc

    base_cmd = [
        sys.executable, "-m", "pytest", "-v",
        *pytest_extras,
        *PYTEST_SELECTORS[target],
        *extra,
    ]

    if repeat == 1:
        info("exec: " + " ".join(base_cmd))
        # ``execvp`` keeps the exit-code semantics simple — pytest's rc is
        # the wrapper's rc. We deliberately do NOT chain a teardown step
        # here: any Qencode-side cleanup belongs in the nightly janitor
        # workflow, not in a per-developer wrapper.
        os.execvp(base_cmd[0], base_cmd)

    # --repeat path: subprocess loop so we can keep going after a failing
    # iteration (the whole point of flake measurement). Per-iter JUnit XML
    # files are what scripts/flake_stats.py consumes.
    junit_dir = junit_dir or (REPO_ROOT / "flake-runs" / target)
    junit_dir.mkdir(parents=True, exist_ok=True)
    info(f"per-iteration JUnit XML directory: {junit_dir}")

    iter_rcs: list[int] = []
    for i in range(1, repeat + 1):
        xml_path = junit_dir / f"run-{i:03d}.xml"
        iter_cmd = [*base_cmd, f"--junitxml={xml_path}"]
        info(f"iteration {i}/{repeat}: " + " ".join(iter_cmd))
        rc = subprocess.call(iter_cmd)
        iter_rcs.append(rc)
        if rc == 0:
            ok(f"iteration {i}/{repeat} passed (rc={rc}, xml={xml_path.name})")
        else:
            warn(f"iteration {i}/{repeat} failed (rc={rc}, xml={xml_path.name})")

    failed_iters = sum(1 for rc in iter_rcs if rc != 0)
    info(
        f"--repeat summary: {repeat - failed_iters}/{repeat} iterations passed "
        f"({failed_iters} failed). XMLs in {junit_dir}."
    )
    hint(
        "next: `python scripts/flake_stats.py --local "
        f"{junit_dir}` for per-test flake rates"
    )
    # Non-zero exit if ANY iteration failed — CI gate semantics.
    return 0 if failed_iters == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""L3 fixtures & global skip guard.

By default this package is collected but every test reports ``skipped``.
Set ``L3_INTEGRATION=1`` (and the required ``L3_*`` vars — see
``_support/env.py``) to enable. We also fail fast if ``NO_NETWORK=1`` is set
together with ``L3_INTEGRATION=1``, because L3 by definition needs real
egress to portal-qa and api-qa.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from urllib.parse import urlparse

import pytest

from qencode_mcp import bridge
from qencode_mcp.config import config as live_config
from qencode_mcp.keys import load_signing_key
from tests.integration._support import call_context, env, job_budget, seed
from tests.integration._support.call_context import DirectCallContext

# ---------------------------------------------------------------------------
# Collection-time skip
# ---------------------------------------------------------------------------


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if not env.is_enabled():
        skip = pytest.mark.skip(
            reason=(
                "L3 disabled — set L3_INTEGRATION=1 plus the L3_* env vars "
                "from tests/integration/_support/env.py to run"
            )
        )
        for item in items:
            if str(item.fspath).replace("\\", "/").find("/tests/integration/") != -1:
                item.add_marker(skip)
        return

    if os.environ.get("NO_NETWORK") == "1":
        raise pytest.UsageError(
            "L3_INTEGRATION=1 is incompatible with NO_NETWORK=1: L3 tests "
            "need real egress to portal-qa and api-qa."
        )

    missing = env.missing_direct_vars()
    if missing:
        skip = pytest.mark.skip(
            reason=f"L3 enabled but missing env vars: {', '.join(missing)}"
        )
        for item in items:
            if str(item.fspath).replace("\\", "/").find("/tests/integration/") == -1:
                continue
            # Prod smoke (l3_prod) is JWKS-only: it needs L3_PROD_URL, not the
            # QA tenant creds in REQUIRED_DIRECT. Let it run from a prod-only
            # profile (env.prod) whose identity fields are still blank.
            if "l3_prod" in item.keywords:
                continue
            item.add_marker(skip)


# ---------------------------------------------------------------------------
# Session-scoped configuration
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def l3_config() -> env.L3Config:
    return env.load()


@pytest.fixture(scope="session", autouse=True)
def _swap_live_config_for_l3() -> Iterator[None]:
    """Replace the test-stub config injected by the root conftest with live QA values.

    The root ``tests/conftest.py`` calls ``install_test_env`` before importing
    ``qencode_mcp.config``, leaving ``config.config`` pointing at
    ``http://127.0.0.1:8080`` / ``https://portal.test.local`` / etc. For L3
    we point everything at the real QA endpoints from ``L3_*`` env, and
    we re-derive the bridge's ES256 key material from the real PEM.

    Prod-smoke-only runs (``env.prod``, ``l3_prod`` JWKS check) carry no QA
    tenant creds — ``env.load()`` would raise on the blank identity fields. We
    detect that here and skip the swap entirely; those tests hit the public
    prod URL directly and never touch ``live_config`` / ``bridge``.
    """
    if env.missing_direct_vars():
        yield
        return

    l3_config = env.load()
    saved = {
        "AS_ISSUER": live_config.AS_ISSUER,
        "AS_JWKS_URL": live_config.AS_JWKS_URL,
        "RESOURCE_URL": live_config.RESOURCE_URL,
        "PORTAL_DERIVE_URL": live_config.PORTAL_DERIVE_URL,
        "PORTAL_STORAGE_DERIVE_URL": live_config.PORTAL_STORAGE_DERIVE_URL,
        "QENCODE_API_BASE": live_config.QENCODE_API_BASE,
        "RS_PRIVATE_KEY_PEM": live_config.RS_PRIVATE_KEY_PEM,
        "MCP_INSTANCE_ID": live_config.MCP_INSTANCE_ID,
        "_bridge_PEM": bridge._PEM,
        "_bridge_KID": bridge._KID,
        "_bridge_JWK": bridge._JWK,
    }

    live_config.AS_ISSUER = l3_config.as_issuer
    live_config.AS_JWKS_URL = l3_config.as_jwks_url
    live_config.RESOURCE_URL = l3_config.resource_url
    live_config.PORTAL_DERIVE_URL = l3_config.portal_derive_url
    live_config.PORTAL_STORAGE_DERIVE_URL = l3_config.portal_storage_derive_url
    live_config.QENCODE_API_BASE = l3_config.qencode_api_base
    live_config.RS_PRIVATE_KEY_PEM = l3_config.rs_private_key_pem
    live_config.MCP_INSTANCE_ID = l3_config.instance_id

    kid, pem, jwk = load_signing_key(l3_config.rs_private_key_pem)
    bridge._KID = kid
    bridge._PEM = pem
    bridge._JWK = jwk
    bridge._session_cache.clear()

    # Force tools to build a fresh QencodeClient against the L3 base URL.
    import qencode_mcp.server.tools as tools_module

    tools_module._client = None

    try:
        yield
    finally:
        live_config.AS_ISSUER = saved["AS_ISSUER"]
        live_config.AS_JWKS_URL = saved["AS_JWKS_URL"]
        live_config.RESOURCE_URL = saved["RESOURCE_URL"]
        live_config.PORTAL_DERIVE_URL = saved["PORTAL_DERIVE_URL"]
        live_config.PORTAL_STORAGE_DERIVE_URL = saved["PORTAL_STORAGE_DERIVE_URL"]
        live_config.QENCODE_API_BASE = saved["QENCODE_API_BASE"]
        live_config.RS_PRIVATE_KEY_PEM = saved["RS_PRIVATE_KEY_PEM"]
        live_config.MCP_INSTANCE_ID = saved["MCP_INSTANCE_ID"]
        bridge._PEM = saved["_bridge_PEM"]
        bridge._KID = saved["_bridge_KID"]
        bridge._JWK = saved["_bridge_JWK"]
        bridge._session_cache.clear()
        tools_module._client = None


@pytest.fixture(scope="session")
def l3_budget() -> job_budget.JobBudget:
    return job_budget.from_env()


@pytest.fixture
def mcp_ctx(l3_config: env.L3Config) -> DirectCallContext:
    return DirectCallContext(
        user_sub=l3_config.user_sub,
        project_id=l3_config.project_id,
        account_id=l3_config.account_id,
    )


@pytest.fixture(autouse=True)
def _reset_qencode_client_per_test() -> Iterator[None]:
    """Reset the singleton ``QencodeClient`` before every L3 test.

    ``QencodeClient.__init__`` constructs ``httpx.AsyncClient`` eagerly, which
    binds to whichever asyncio event loop is running at that moment.
    pytest-asyncio (function-scoped loop) closes the loop at the end of each
    test, so the next test inherits a singleton whose underlying client is
    glued to a dead loop -> ``RuntimeError: Event loop is closed`` on the
    first call. Dropping the cache here means each test builds a fresh client
    against the current loop. The bridge session cache is cleared too so a
    stale entry can't mask a real portal regression.
    """
    import qencode_mcp.server.tools as tools_module

    tools_module._client = None
    bridge._session_cache.clear()
    yield
    tools_module._client = None


# ---------------------------------------------------------------------------
# Skip-helpers used by tests that depend on optional resources
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def seed_videos() -> dict[str, seed.SeedVideo]:
    """Loaded once per session — pure JSON read, no side effects.

    Session scope (rather than function) is what lets module-scoped fixtures
    like `contract/test_response_schemas.py::captured_responses` depend on
    it without `ScopeMismatch`. There's nothing per-test about this data.
    """
    if not seed.real_videos_available():
        pytest.skip("Seed videos manifest still contains placeholder URLs")
    return seed.load_videos()


# ---------------------------------------------------------------------------
# Terminal summary: list every Qencode job created during this run.
# ---------------------------------------------------------------------------


def _portal_root_from_env() -> str:
    """Derive a clickable portal-UI base from L3_PORTAL_DERIVE_URL.

    We deliberately rely on ``L3_PORTAL_DERIVE_URL`` (e.g.
    ``https://portal-qa.qencode.com/internal/mcp/derive-session-token``)
    rather than ``L3_RESOURCE_URL``: the derive URL is always the
    portal host, while ``RESOURCE_URL`` is the MCP RS host (different
    subdomain). Returns empty string if nothing usable is configured.
    """
    raw = os.environ.get("L3_PORTAL_DERIVE_URL", "")
    if not raw:
        return ""
    parsed = urlparse(raw)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _ledger_dump_path() -> str | None:
    """Where to dump the on-disk job ledger, if anywhere.

    Two priorities:
    1. ``L3_JOB_LEDGER_FILE`` — explicit override, lets CI pin the file
       name and feed it straight into ``scripts/l3_cleanup.py``.
    2. Repo root — fall back to ``l3-jobs-<run_id>.log`` so a local run
       leaves an artefact the janitor / operator can grep later.

    Returns ``None`` to suppress the dump entirely (set
    ``L3_JOB_LEDGER_FILE=`` to opt out).
    """
    explicit = os.environ.get("L3_JOB_LEDGER_FILE")
    if explicit is not None:
        return explicit or None
    run_id = (
        os.environ.get("GITHUB_RUN_ID")
        or os.environ.get("L3_RUN_SHA")
        or "local"
    )[:12]
    return f"l3-jobs-{run_id}.log"


def _dump_ledger(jobs: list[dict[str, str]], path: str) -> None:
    """Write ``jobs`` in the exact format ``l3_cleanup.py`` reads.

    Columns: ``task_token  tool  payload``, space-separated, header
    line for human readers. We do NOT use CSV or JSON here on purpose —
    the cleanup script's parser is forgiving by design (handles missing
    payload, header lines, blank lines) so adding structure would just
    move the parsing burden into the janitor.
    """
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"{'task_token':<34}  {'tool':<18}  payload\n")
            fh.write(f"{'-' * 34}  {'-' * 18}  {'-' * 40}\n")
            for j in jobs:
                fh.write(
                    f"{j['task_token']:<34}  {j['tool']:<18}  {j['payload']}\n"
                )
    except OSError:
        # The summary still prints to stdout; if the disk dump fails
        # (read-only FS, etc.) we don't want to break the test report.
        pass


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter,
    exitstatus: int,
    config: pytest.Config,
) -> None:
    """After an L3 run, print every Qencode job we kicked off + a UI link.

    Without this, the operator has to either turn on raw debug logging or
    grep individual test outputs to find the `task_token` of each created
    job — and the portal job-history UI does not (today) expose a stable
    filter on our `mcp_instance_id`, so people end up scrolling pages to
    find their own artefacts. Surfacing the ledger here closes the loop:
    one glance after pytest exits tells you exactly which `Job ID`s to
    look for in portal.

    We also dump the same ledger to disk (default
    ``l3-jobs-<run_id>.log``) so a separate ``if: always()`` teardown
    step — or the nightly janitor cron — can read it without parsing
    pytest's terminal output. See ``scripts/l3_cleanup.py``.

    Quiet on non-L3 runs (no jobs recorded -> nothing to print).
    """
    if not env.is_enabled():
        return
    jobs = call_context.RECORDED_JOBS
    if not jobs:
        return

    tw = terminalreporter._tw
    tw.sep("=", f"Qencode jobs created during this run ({len(jobs)})")
    # Header — payload usually has the qa-<sha>-<test>-<uuid> tag so
    # operators can grep portal/Qencode dashboards by SHA later.
    tw.line(f"  {'task_token':<34}  {'tool':<18}  payload")
    tw.line(f"  {'-' * 34}  {'-' * 18}  {'-' * 40}")
    for j in jobs:
        tw.line(f"  {j['task_token']:<34}  {j['tool']:<18}  {j['payload']}")

    dump_path = _ledger_dump_path()
    if dump_path:
        _dump_ledger(jobs, dump_path)
        tw.line("")
        tw.line(f"  Ledger written to: {dump_path}")
        tw.line(
            "  (consumed by scripts/l3_cleanup.py --report-only / --list-portal)"
        )

    portal_root = _portal_root_from_env()
    if portal_root:
        tw.line("")
        # No deep-link to a specific job — portal UI doesn't have a
        # task_token-based deep URL today. The list view is the right
        # entry point; the operator grep matches the Job ID column.
        tw.line(f"  Look up these task_tokens in: {portal_root}/transcoding/job-history")

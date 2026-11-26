"""L3 Media Storage — the 5 bucket tools against live QA (QCD-4422).

These exercise the *second* deputy bridge (RS → portal
``derive-storage-access`` → Qencode S3 gateway), which L2 can only mock.
The load-bearing thing L3 proves over L2 is that the presigned URL the
portal hands back **actually works** against the gateway: the round-trip
test uploads bytes (or reuses a previous run's object) and then GETs
them back over the returned URL.

All four tests are marked ``l3_full_only`` so they run in the FULL manual
integration run (``RUN_INTEGRATION`` + ``INTEGRATION_CREATE_JOBS=on``) but
NOT the nightly *cheap* cron. That's deliberate: the portal
``derive-storage-access`` endpoint is QA-only for now, so on the prod
profile these FAIL (clean ``404``/not-found from the bridge) until storage
ships to prod — keeping them out of the nightly cheap run means the prod
``main`` nightly stays green in the meantime. Against QA
(``scripts/integration.py qa storage``) they pass today.

* **Read-only** — bridge derive + ``list_buckets`` (no side effects, no
  seed data).
* **Writes** — ``create_bucket`` idempotency and the full
  ingest→list→download round-trip. Deterministic bucket name + fixed key
  make re-runs idempotent (create → ``exists``; ingest no-ops with
  ``object_exists`` if the key is already there), so the absence of a
  delete tool doesn't leak new artefacts each run.
"""

from __future__ import annotations

import os

import httpx
import pytest

from qencode_mcp import bridge
from tests.integration._support.call_context import DirectCallContext
from tests.integration._support.env import L3Config
from tests.integration._support.seed import SeedVideo
from tests.integration._support.tool_schemas import validate_tool_output

pytestmark = [pytest.mark.l3, pytest.mark.l3_full_only]

_REGION = "us-west"


def _bucket_name(l3_config: L3Config) -> str:
    """Deterministic, tenant-scoped bucket name.

    Deterministic so re-runs are idempotent (``create_bucket`` returns
    ``exists``). Ingest uses a stable key; if a previous run already stored
    it, ``download_url_to_bucket`` returns ``object_exists`` and the test
    continues from listing/download rather than overwriting. Scoped by the
    profile tag prefix + the project-id prefix so it is very unlikely to
    collide with a bucket owned by another account (which would surface as
    ``bucket_conflict``).
    """
    prefix = os.environ.get("L3_TAG_PREFIX", "qa")
    proj8 = l3_config.project_id.replace("-", "")[:8]
    return f"{prefix}-mcp-l3-{proj8}"


# ---------------------------------------------------------------------------
# Read-only — no side effects, no seed data. Storage viability check.
# ---------------------------------------------------------------------------


async def test_derive_storage_access_list_buckets_real(l3_config: L3Config) -> None:
    """The storage bridge JWT is minted, portal accepts it, envelope comes back.

    This is the storage twin of ``test_derive_session_token_real_portal``:
    it proves the whole RS→portal ``derive-storage-access`` path (ES256
    JWT with the storage ``aud``/``purpose``, portal validation, response
    envelope) works end to end, independent of the tool layer.
    """
    body = await bridge.derive_storage_access(
        l3_config.user_sub, l3_config.project_id, "list_buckets"
    )
    assert isinstance(body, dict), body
    assert isinstance(body.get("buckets"), list), body


async def test_list_buckets_happy(mcp_ctx: DirectCallContext) -> None:
    """``list_buckets`` dispatches through the tool layer and matches its schema."""
    result = await mcp_ctx.call_tool("list_buckets", {})
    validate_tool_output("list_buckets", result)
    assert isinstance(result["buckets"], list)


# ---------------------------------------------------------------------------
# Writes — real bucket + object side effects.
# ---------------------------------------------------------------------------


async def test_create_bucket_idempotent(
    mcp_ctx: DirectCallContext, l3_config: L3Config
) -> None:
    """First create yields created/exists; a repeat is a no-op ``exists``."""
    name = _bucket_name(l3_config)

    first = await mcp_ctx.call_tool(
        "create_bucket", {"name": name, "region": _REGION}
    )
    validate_tool_output("create_bucket", first)
    assert first["bucket"] == name, first
    assert first["status"] in {"created", "exists"}, first

    second = await mcp_ctx.call_tool(
        "create_bucket", {"name": name, "region": _REGION}
    )
    validate_tool_output("create_bucket", second)
    assert second["status"] == "exists", second


async def test_storage_roundtrip_e2e(
    mcp_ctx: DirectCallContext,
    l3_config: L3Config,
    seed_videos: dict[str, SeedVideo],
) -> None:
    """Ingest a public URL, see it in the listing, download it back.

    The final HTTP GET on the returned URL is the whole point: it proves
    the presigned signature the portal generated is valid against the
    Qencode S3 gateway — the one thing L2's mocks cannot verify. The byte
    count is asserted to match the ingested size so a truncated or wrong
    object can't pass.
    """
    name = _bucket_name(l3_config)
    key = "l3/roundtrip.mp4"
    source = seed_videos["tiny_mp4"].url

    # Ensure the destination bucket exists (idempotent).
    await mcp_ctx.call_tool("create_bucket", {"name": name, "region": _REGION})

    # 1. Server-side ingest (synchronous transfer). A previous run may
    # already own this key — ingest does not overwrite.
    uploaded = await mcp_ctx.call_tool(
        "download_url_to_bucket",
        {"source_url": source, "bucket": name, "key": key},
    )
    validate_tool_output("download_url_to_bucket", uploaded)
    assert uploaded["bucket"] == name and uploaded["key"] == key, uploaded
    if uploaded["status"] == "object_exists":
        listing = await mcp_ctx.call_tool(
            "list_objects", {"bucket": name, "prefix": "l3/"}
        )
        validate_tool_output("list_objects", listing)
        match = next((o for o in listing["objects"] if o["key"] == key), None)
        assert match is not None, listing
        size = int(match["size"])
        assert size > 0, match
    else:
        assert uploaded["status"] == "uploaded", uploaded
        assert uploaded["size_bytes"] > 0, uploaded
        size = uploaded["size_bytes"]

    # 2. The uploaded key is visible in the listing.
    listing = await mcp_ctx.call_tool("list_objects", {"bucket": name, "prefix": "l3/"})
    validate_tool_output("list_objects", listing)
    keys = [o["key"] for o in listing["objects"]]
    assert key in keys, f"uploaded key {key!r} not in listing: {keys}"

    # 3. The download URL actually resolves and returns the same bytes.
    dl = await mcp_ctx.call_tool("get_download_url", {"bucket": name, "key": key})
    validate_tool_output("get_download_url", dl)
    assert dl["method"] == "GET", dl
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as http:
        resp = await http.get(dl["url"])
    assert resp.status_code == 200, (
        f"download URL did not resolve (HTTP {resp.status_code}); the portal's "
        f"presigned signature may be invalid against the gateway"
    )
    assert len(resp.content) == size, (
        f"downloaded {len(resp.content)} bytes but ingested {size}"
    )

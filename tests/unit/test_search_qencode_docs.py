"""L2: search_qencode_docs — local docs only (TZ A) + B-category limits/query.

docs/testing.md §"Test categories" — Category B (Input validation):
search edges include empty / whitespace queries, ``limit=0``, ``limit < 0``,
and absurdly large ``limit``. The tool currently delegates to
``docs.search(query, limit)`` which uses Python slicing — ``hits[:0]``,
``hits[:-1]``, ``hits[:99999]`` — so observable behaviour is a Python
slice artifact, NOT a documented contract. Pinning the artifact means
any future "let's add explicit validation" PR has to update this file
deliberately.
"""

from __future__ import annotations

import pytest

from qencode_mcp.server import search_qencode_docs
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_returns_hits_without_api_calls(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await search_qencode_docs("hls", limit=3)
    assert result["hits"]
    assert result["hits"][0]["uri"].startswith("qencode://")
    assert fake.calls == []


@pytest.mark.asyncio
async def test_hits_capped_by_limit(respx_with_fake) -> None:
    """``limit`` actually caps the result count for a query that matches more."""
    _, _fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        # "video" is a broad term that hits many recipes / docs.
        narrow = await search_qencode_docs("video", limit=2)
        wide = await search_qencode_docs("video", limit=100)
    assert len(narrow["hits"]) == 2
    assert len(narrow["hits"]) < len(wide["hits"]), (
        "limit=2 returned same count as limit=100; either limit is being "
        "ignored or no query matches >2 entries — both are bugs."
    )


# ---------------------------------------------------------------------------
# Category B — input validation: query
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        pytest.param("", id="empty"),
        pytest.param("   ", id="whitespace"),
        pytest.param("\t\n", id="tabs_newlines"),
    ],
)
async def test_blank_query_returns_empty_hits(respx_with_fake, query: str) -> None:
    """Blank query → empty hits. Agents occasionally pass `""` when the
    user said "search docs"; returning ``hits: []`` is safer than dumping
    every doc back to the model.
    """
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await search_qencode_docs(query)
    assert result["hits"] == [], (
        f"blank query {query!r} returned non-empty hits — agents would get a "
        f"huge low-signal dump back."
    )
    assert fake.calls == [], "search_qencode_docs must not hit the API"


# ---------------------------------------------------------------------------
# Category B — input validation: limit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_limit_zero_returns_empty(respx_with_fake) -> None:
    _, _fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await search_qencode_docs("video", limit=0)
    assert result["hits"] == [], result


@pytest.mark.asyncio
async def test_huge_limit_returns_all_matches_without_error(respx_with_fake) -> None:
    """A massive ``limit`` (e.g. 10⁶) does NOT allocate / hang — Python
    slice ``hits[:10**6]`` is O(min(len, limit)).
    """
    _, _fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await search_qencode_docs("video", limit=10**6)
    assert isinstance(result["hits"], list)
    # KB has ~20 entries today; pinning a hard upper bound prevents a future
    # "the docs returned 10k hits" surprise.
    assert len(result["hits"]) < 200, (
        f"search returned {len(result['hits'])} hits for limit=10^6 — knowledge "
        f"base shouldn't have that many entries; suspect a duplicate-emit bug."
    )


@pytest.mark.asyncio
async def test_negative_limit_currently_uses_python_slice_quirk(
    respx_with_fake,
) -> None:
    """``limit = -1`` is forwarded to ``hits[:limit]`` → ``hits[:-1]``,
    which DROPS the last entry instead of clamping to zero. We pin this
    Python slice artifact so:

    * A future PR that adds explicit ``limit = max(limit, 0)`` validation
      flips this test and forces an explicit "we changed the negative-limit
      contract" review.
    * Anyone reading the test learns the current behaviour without having
      to chase the slice through the call chain.
    """
    _, _fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        all_hits = await search_qencode_docs("video", limit=10**6)
        minus_one = await search_qencode_docs("video", limit=-1)
    expected = len(all_hits["hits"]) - 1
    if expected < 0:
        expected = 0
    assert len(minus_one["hits"]) == expected, (
        f"limit=-1 dropped {len(all_hits['hits']) - len(minus_one['hits'])} hits, "
        f"expected exactly 1 dropped (Python slice [:-1] artifact). If this "
        f"asserts now, the tool got explicit validation — update the doc and "
        f"either fix or delete this test."
    )

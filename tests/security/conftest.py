"""Shared constants and helpers for L5 security tests.

The OWASP MCP Top 10 is the **canonical anchor** for L5 coverage in this
repo — every test under ``tests/security/`` must cite at least one
``MCP0[1-9]`` / ``MCP10`` code in its module docstring. The mapping
below is the one we use for reviews; rewording an entry is fine, but
**removing or renumbering an entry breaks the anchor** — coordinate
with reviewers before changing the set itself.

| Code  | Class                                                 | Lives in |
| ----- | ----------------------------------------------------- | -------- |
| MCP01 | Sensitive information disclosure (secret leakage)     | ``secrets/`` |
| MCP02 | Insecure tool definition / annotation lies            | ``schema/`` [#L1note]_ |
| MCP03 | Tool description / schema poisoning                   | ``schema/`` [#L1note]_ |
| MCP04 | Authentication & token handling                       | ``auth/`` |
| MCP05 | Insecure tool invocation (SSRF, injection, traversal) | ``injection/`` |
| MCP06 | Indirect prompt injection via untrusted upstream data | ``prompt_injection/`` |
| MCP07 | Excessive agency / capability creep                   | ``auth/``, ``injection/`` |
| MCP08 | Confused deputy                                       | ``auth/`` |
| MCP09 | Supply chain (deps, install-time description tamper)  | CI scanners + ``schema/`` |
| MCP10 | Denial of service / resource exhaustion               | ``dos/`` |

.. [#L1note] MCP02/MCP03 are also pinned at L1 via
   ``tests/protocol/annotations.expected.json`` and
   ``tests/protocol/test_tool_description_hashes.py`` — the L5 files in
   ``schema/`` add adversarial-content checks (zero-width, RTL,
   ``<IMPORTANT>``-style smuggling) on top of those snapshots.

See ``docs/security/THREAT_MODEL.md`` §2 for the adversary-to-code
mapping; see the implementation plan ("Phase 3 — Implementation steps")
for the file-level breakdown.
"""

from __future__ import annotations

import pytest

from tests.unit._fakes.qencode import FakeQencode

# Re-export L2 tool-test fixtures so security tests that exercise tool
# functions directly (SSRF, scope, output sanitisation) get the same
# wiring as ``tests/unit/`` without duplicating it. These fixtures
# (``_clear_auth_context`` / ``_isolate_tool_globals`` — autouse) reset
# the auth context var and the cached ``QencodeClient`` between tests
# so a leaking global from one tool call can't bleed into the next.
# They are layer-agnostic and would belong in ``tests/conftest.py``;
# they live in ``tests/unit/conftest.py`` for historical reasons and
# moving them up is out of scope for this PR.
from tests.unit.conftest import (  # noqa: F401, E402
    _clear_auth_context,
    _isolate_tool_globals,
    fake_qencode,
    fake_storage,
    respx_with_fake,
)

OWASP_MCP_CODES: frozenset[str] = frozenset(f"MCP{n:02d}" for n in range(1, 11))
"""Canonical set ``{MCP01, MCP02, …, MCP10}`` enforced by ``test_owasp_coverage``."""


def assert_no_upstream_call(fake: FakeQencode) -> None:
    """Defence-in-depth assertion: the tool rejected input before hitting Qencode.

    Use after a tool call that is expected to fail validation (bad URL,
    bad scope, oversize payload, …). The connector's contract is that
    attacker-controlled garbage must never be forwarded to the upstream
    API, even if the API would itself reject it — because:

    * we pay round-trip cost and rate-limit budget for nothing;
    * upstream error messages echo input back, widening the injection
      surface (see THREAT_MODEL.md §2, T1);
    * the user gets an opaque "upstream error" instead of a clear
      "you passed X, change it to Y" hint.

    Pair this with the matching positive assertion (``pytest.raises``)
    so the failure mode is "request was made AND rejected" vs.
    "request was rejected without ever touching the boundary".
    """
    if fake.calls:
        paths = [c.path for c in fake.calls]
        raise AssertionError(
            "Expected no upstream Qencode call, but the fake recorded: "
            f"{paths}. Tool validation must reject the input BEFORE "
            "reaching the QencodeClient (see THREAT_MODEL.md §3, boundary B3)."
        )


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests._support import fake_dns

    fake_dns.install(monkeypatch)

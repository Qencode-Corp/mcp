"""Meta-test: every L5 security test file cites at least one OWASP MCP code.

This test ties the L5 suite to a public taxonomy (MCP01–MCP10) so a
reviewer can audit *coverage* without re-reading every file. Anchoring
also makes it cheap to spot blind spots: grep ``tests/security/`` for
each code; zero hits = a category we forgot.

Covers MCP01, MCP02, MCP03, MCP04, MCP05, MCP06, MCP07, MCP08, MCP09,
MCP10 collectively — this file is the *meta* enforcement layer, not a
test of any single code. The codes are intentionally listed in the
docstring so this file passes its own check (the rule applies to
``test_*.py`` under ``tests/security/``, including itself).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.security.conftest import OWASP_MCP_CODES

pytestmark = pytest.mark.security

_SECURITY_ROOT = Path(__file__).resolve().parent


def _security_test_files() -> list[Path]:
    return sorted(_SECURITY_ROOT.rglob("test_*.py"))


def _cited_codes_in_module_docstring(path: Path) -> set[str]:
    """Return the OWASP MCP codes cited in the module docstring of ``path``.

    Uses AST so we only inspect the actual module docstring — not arbitrary
    string literals that happen to contain ``MCPnn``. A test that mentions
    a code only in a comment or a string constant deeper in the file does
    NOT satisfy the rule: the docstring is the contract a reviewer reads.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    docstring = ast.get_docstring(tree) or ""
    return OWASP_MCP_CODES.intersection(_extract_codes(docstring))


def _extract_codes(text: str) -> set[str]:
    """Return every ``MCPnn`` token in ``text`` (two-digit numeric only)."""
    import re

    return set(re.findall(r"MCP\d{2}", text))


def test_every_security_test_cites_an_owasp_code() -> None:
    """Each ``tests/security/**/test_*.py`` must reference ≥1 OWASP MCP code.

    Failure mode: a new test file under ``tests/security/`` does not
    state which OWASP MCP Top 10 code it covers. Fix: add the code(s)
    to the module docstring, e.g.::

        \"\"\"MCP05 (insecure tool invocation): SSRF defence for source_url.\"\"\"

    Multiple codes are fine — separate with '/' for the common case
    where a single test guards two related categories::

        \"\"\"MCP06/MCP07: untrusted upstream data is wrapped and sanitised.\"\"\"

    The canonical code set lives in ``tests/security/conftest.py``
    (``OWASP_MCP_CODES``). The mapping table in that module's docstring
    is the suggested home for each code — adding a test in
    ``injection/`` that cites MCP06 (a prompt_injection/ code) is
    allowed but probably means the file is in the wrong folder.
    """
    test_files = _security_test_files()
    missing: list[str] = []
    for path in test_files:
        cited = _cited_codes_in_module_docstring(path)
        if not cited:
            rel = path.relative_to(_SECURITY_ROOT)
            missing.append(
                f"  - {rel}: module docstring cites no OWASP MCP code "
                "(add 'MCP05' / 'MCP06' / ... to the first triple-quoted block)"
            )

    if missing:
        raise AssertionError(
            "L5 OWASP-coverage anchor missing on:\n"
            + "\n".join(missing)
            + "\n\nCanonical code set: "
            + ", ".join(sorted(OWASP_MCP_CODES))
            + "\nSee tests/security/conftest.py module docstring for the "
            "code-to-folder mapping."
        )


def test_canonical_code_set_is_intact() -> None:
    """Pin OWASP_MCP_CODES at exactly MCP01..MCP10.

    The OWASP MCP Top 10 is the contract Phase 3 was scoped against;
    silently expanding/shrinking the set would invalidate the
    implementation plan and the THREAT_MODEL.md adversary tags. If
    OWASP publishes an MCP11 (or merges entries), update this test
    deliberately in the same PR as the doc updates.
    """
    expected = {f"MCP{n:02d}" for n in range(1, 11)}
    assert expected == OWASP_MCP_CODES, (
        "OWASP_MCP_CODES drifted from MCP01..MCP10: "
        f"missing={sorted(expected - OWASP_MCP_CODES)}, "
        f"extra={sorted(OWASP_MCP_CODES - expected)}"
    )

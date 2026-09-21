"""L5 / MCP01: unit tests for ``secrets_filter.redact_known_secrets``.

These tests pin the regex contract of the redaction function in
isolation, before the integration tests prove it is wired into the
production code paths (output sanitiser, bridge error message).

Pattern coverage matrix — each pattern has positive and negative
samples so we catch both over-redaction (mangling legitimate
identifiers) and under-redaction (missing a real secret):

| Pattern             | Positive case            | Negative case      |
| ------------------- | ------------------------ | ------------------ |
| PEM private key     | Multiline BEGIN…END      | Plain prose        |
| JWT-shaped          | ``eyJ…``.``…``.``…``     | UUID, asset hash   |
| ``Bearer <token>``  | Realistic JWT-as-bearer  | ``Bearer is req.`` |
| ``session_token=…`` | Form-encoded value       | ``session_token``  |

Anchored at OWASP MCP01 and THREAT_MODEL.md §1 (A1–A3).
"""

from __future__ import annotations

import pytest

from qencode_mcp.secrets_filter import REDACTION, redact_known_secrets

# A synthetic-but-shape-correct JWT. Three base64url segments
# separated by dots; the header starts with ``eyJ`` because every
# JOSE header serialises ``{"`` as ``eyJ`` in base64url. The body
# and signature are nonsense, which is what we want — we are
# testing the *shape* the regex matches, not real auth material.
_FAKE_JWT = (
    "eyJhbGciOiJFUzI1NiIsImtpZCI6ImZha2UifQ"
    ".eyJpc3MiOiJodHRwczovL3Rlc3QvIn0"
    ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)

_FAKE_PEM = (
    "-----BEGIN PRIVATE KEY-----\n"
    "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDFakeKeyForTest\n"
    "ThisIsNotARealKeyJustShapeForTheRegexBlobBlobBlobBlobBlobBlobBlob\n"
    "-----END PRIVATE KEY-----"
)

pytestmark = pytest.mark.security


# ---------------------------------------------------------------------------
# REDACTION contract
# ---------------------------------------------------------------------------


def test_redaction_constant_is_the_expected_literal() -> None:
    """Pin the placeholder so log-scraping CI rules can rely on it."""
    assert REDACTION == "***REDACTED***", (
        f"REDACTION drifted to {REDACTION!r}. Downstream alerting may grep "
        f"the old value — update both this assertion and any external "
        f"runbooks that reference the previous string."
    )


def test_empty_input_passes_through() -> None:
    assert redact_known_secrets("") == ""


def test_idempotent() -> None:
    """Running redaction twice equals running once.

    Important for the defence-in-depth wiring: ``sanitize._walk`` and
    ``bridge.derive_session_token`` both call ``redact_known_secrets``
    on overlapping data paths. If the function were not idempotent
    we would accumulate placeholders or mangle them.
    """
    once = redact_known_secrets(f"Authorization: Bearer {_FAKE_JWT}")
    twice = redact_known_secrets(once)
    assert once == twice


# ---------------------------------------------------------------------------
# PEM private key
# ---------------------------------------------------------------------------


def test_redacts_pem_private_key_block() -> None:
    out = redact_known_secrets(f"key:\n{_FAKE_PEM}\nend.")
    assert REDACTION in out
    assert "BEGIN PRIVATE KEY" not in out
    assert "FakeKey" not in out


@pytest.mark.parametrize(
    "label",
    ["RSA ", "EC ", "OPENSSH ", "ENCRYPTED ", "DSA ", ""],
)
def test_redacts_every_pem_key_variant_label(label: str) -> None:
    """The regex covers the labels that appear in the wild.

    ``-----BEGIN PRIVATE KEY-----`` is PKCS#8 (unlabelled), the
    others are legacy / OpenSSH formats we may encounter if a
    misconfigured deployment loads the wrong file. All MUST be
    scrubbed.
    """
    block = (
        f"-----BEGIN {label}PRIVATE KEY-----\n"
        "Z0FBQUFBQmZha2VrZXljb250ZW50Zm9yc2hhcGV0ZXN0aW5nb25seQ==\n"
        f"-----END {label}PRIVATE KEY-----"
    )
    out = redact_known_secrets(block)
    assert out == REDACTION


def test_two_distinct_pem_blocks_redacted_independently() -> None:
    """Non-greedy matcher must not collapse two blocks into one window.

    Otherwise everything between the first BEGIN and the last END —
    including any plain text in between — gets eaten by a single
    placeholder, hiding context the reader needs.
    """
    out = redact_known_secrets(f"{_FAKE_PEM}\nmiddle text\n{_FAKE_PEM}")
    assert out.count(REDACTION) == 2
    assert "middle text" in out


def test_pem_redaction_keeps_surrounding_text() -> None:
    """We replace the BLOCK, not the whole error message."""
    out = redact_known_secrets(f"hello\n{_FAKE_PEM}\nworld")
    assert out.startswith("hello\n")
    assert out.endswith("\nworld")


# ---------------------------------------------------------------------------
# JWT-shaped
# ---------------------------------------------------------------------------


def test_redacts_jwt_shaped_string() -> None:
    out = redact_known_secrets(f"got token {_FAKE_JWT} from portal")
    assert _FAKE_JWT not in out
    assert REDACTION in out
    assert out.startswith("got token ")
    assert out.endswith(" from portal")


def test_jwt_redaction_handles_url_safe_chars() -> None:
    """The regex accepts the canonical base64url alphabet (``-``, ``_``)."""
    jwt_with_url_safe = "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ0ZXN0In0.abc-_def-_ghi-_"
    out = redact_known_secrets(jwt_with_url_safe)
    assert out == REDACTION


@pytest.mark.parametrize(
    "benign",
    [
        "a.b.c",  # too short
        "abc.def.ghi",  # missing eyJ prefix
        "task-token-0123456789abcdef0123456789abcdef",  # hex blob, no dots
        "550e8400-e29b-41d4-a716-446655440000",  # UUID
        "1.2.3",  # version string
        "image.thumb.001.jpg",  # filename with dots
    ],
)
def test_does_not_falsely_redact_jwt_lookalike(benign: str) -> None:
    """Negative pin: things that LOOK dot-separated but are not JWTs.

    UUIDs and version strings come back from Qencode all the time;
    mangling them would break callers that round-trip ``task_token``
    or display version strings.
    """
    assert redact_known_secrets(benign) == benign


# ---------------------------------------------------------------------------
# Bearer header
# ---------------------------------------------------------------------------


def test_redacts_bearer_token_keeps_keyword() -> None:
    """The literal word ``Bearer`` survives so a log reader still sees the kind."""
    out = redact_known_secrets(f"Authorization: Bearer {_FAKE_JWT}")
    assert "Bearer " in out
    assert REDACTION in out
    assert _FAKE_JWT not in out


def test_bearer_is_case_insensitive() -> None:
    """Some clients send ``bearer`` lowercase; both must match."""
    for variant in ("bearer", "Bearer", "BEARER", "BeArEr"):
        out = redact_known_secrets(f"{variant} {_FAKE_JWT}")
        assert _FAKE_JWT not in out
        assert REDACTION in out


@pytest.mark.parametrize(
    "benign",
    [
        "Bearer is required",  # word in prose, no token
        "Bearer abc",  # too short — 3 < 16 char minimum
        "Subearer eyJ" + "a" * 30,  # wordboundary — not "Bearer"
    ],
)
def test_does_not_falsely_redact_bearer_lookalike(benign: str) -> None:
    """Negative pins for the Bearer regex."""
    assert redact_known_secrets(benign) == benign


# ---------------------------------------------------------------------------
# Form-encoded session_token=… / token=…
# ---------------------------------------------------------------------------


def test_redacts_form_encoded_session_token() -> None:
    out = redact_known_secrets("debug: session_token=fake-session-abc12345&task=xyz")
    assert "session_token=" + REDACTION in out
    assert "task=xyz" in out
    assert "fake-session-abc12345" not in out


def test_redacts_form_encoded_token_key_too() -> None:
    """Qencode's ``/v1/create_task`` POST uses the bare ``token=`` parameter."""
    out = redact_known_secrets("body: token=fake-session-abc12345")
    assert "token=" + REDACTION in out
    assert "fake-session-abc12345" not in out


def test_form_tokens_can_be_skipped() -> None:
    """Usage-analytics JSON keeps CDN ``?token=`` query strings for debug."""
    url = "https://cdn.example.com/in.mp4?token=cdn-token-value"
    assert redact_known_secrets(url, form_tokens=False) == url
    assert "cdn-token-value" not in redact_known_secrets(url)


@pytest.mark.parametrize(
    "benign",
    [
        "the session_token field is required",  # no ``=``, no value
        "session_token=null",  # 4 chars < 8 char minimum
        "see token=12",  # short value
    ],
)
def test_does_not_falsely_redact_form_lookalike(benign: str) -> None:
    assert redact_known_secrets(benign) == benign


# ---------------------------------------------------------------------------
# Composition
# ---------------------------------------------------------------------------


def test_redacts_multiple_distinct_secrets_in_one_string() -> None:
    """A worst-case log line with three different leak shapes at once."""
    text = (
        f"failed: Authorization: Bearer {_FAKE_JWT}; "
        f"private key was {_FAKE_PEM}; "
        f"and body session_token=fake-session-abc12345"
    )
    out = redact_known_secrets(text)
    assert _FAKE_JWT not in out
    assert "BEGIN PRIVATE KEY" not in out
    assert "FakeKey" not in out
    assert "fake-session-abc12345" not in out
    # All three placeholders present and we kept the human-readable scaffolding.
    assert out.count(REDACTION) >= 3
    assert "failed:" in out
    assert "Authorization:" in out


def test_short_innocuous_strings_unchanged() -> None:
    """A baseline smoke check that the redactor is not "redact everything"."""
    for sample in ["hello world", "{}", "200 OK", "queued", "/v1/status", ""]:
        assert redact_known_secrets(sample) == sample

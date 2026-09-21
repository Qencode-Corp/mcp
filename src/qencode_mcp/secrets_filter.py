"""Best-effort secret redaction for outbound strings (MCP01).

Anchored at OWASP MCP01 (sensitive information disclosure) and
``docs/security/THREAT_MODEL.md`` §1 assets A1–A3 (the RS's ES256
signing key, OAuth access tokens, Qencode session tokens).

Two boundaries this module guards:

1. **Upstream responses.** Plumbed into ``sanitize._walk`` so every
   string the connector returns to the MCP client is scrubbed.
   Defence-in-depth: the portal and Qencode API *shouldn't* echo a
   JWT back at us, but if they ever do (debug build, error path,
   future endpoint), we don't forward it to the LLM.
2. **Error messages.** Plumbed into ``bridge.derive_session_token``'s
   ``RuntimeError`` so a portal 4xx/5xx body — which has historically
   contained whole JWTs in QA outages — never reaches the agent
   verbatim.

Patterns are deliberately narrow and high-confidence. We trade
recall (a generic high-entropy string is probably a secret too) for
precision (false positives mangle legitimate task tokens, file
hashes, and base64 thumbnails). Specifically we redact:

* **PEM private-key blocks** — multi-line, ``-----BEGIN ... PRIVATE
  KEY-----`` ... ``-----END ... PRIVATE KEY-----``. The most
  catastrophic leak possible; never appears in legitimate API data.
* **JWT-shaped strings** — three ``base64url`` segments separated by
  ``.``, where the first segment starts with ``eyJ`` (the JOSE
  header for ``{"...`` in base64url). Catches both Bearer tokens we
  mint and any access token a buggy log path emits.
* **``Bearer <token>`` constructs** — the token portion is redacted
  but the ``Bearer`` keyword is kept so log readers see the *kind*
  of leak that was caught.
* **``session_token=<value>``** — the form-encoded form Qencode's
  ``/v1/*`` POST bodies and some debug strings use. We don't redact
  bare opaque strings under that key name (would require parsing the
  containing structure), only the form-encoded surface.

What we deliberately DO NOT redact:

* High-entropy ID-shaped strings (UUIDs, ``task_token``, asset
  hashes). They are not secrets; they are user-visible identifiers
  callers need to round-trip.
* Short bearer-like values (< 16 chars). These are not real
  credentials and the regex would false-positive on words like
  ``Bearer with``.
* Generic ``API key: …`` text. Pattern is too broad — the *value*
  shape varies wildly between providers and the keyword has many
  legitimate prose uses ("the API key field is required").

If a leak surface appears that none of these patterns catches, add
a new one here (with a test sample), not at the call site.
"""

from __future__ import annotations

import re

REDACTION = "***REDACTED***"
"""The placeholder substituted for any matched secret.

Picked to be:

* short enough to embed in logs and error messages without bloating
  them past length caps;
* literally unsearchable as a real secret (no real token contains
  three asterisks);
* unambiguous when grepping a CI log post-incident.
"""

# PEM private-key block. ``[\s\S]`` because ``.`` doesn't cross
# newlines without DOTALL and we don't want to enable DOTALL
# globally (would over-match the JWT pattern). ``+?`` is
# non-greedy so a buffer containing two distinct PEM blocks
# redacts each one separately.
_PEM_PRIVATE_KEY = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED |DSA |)PRIVATE KEY-----"
    r"[\s\S]+?"
    r"-----END (?:RSA |EC |OPENSSH |ENCRYPTED |DSA |)PRIVATE KEY-----"
)

# JWT-shaped strings: three base64url segments joined by dots.
# Anchored on the literal ``eyJ`` prefix (almost all JWTs encode a
# JSON object header starting with ``{"``, which is ``eyJ`` in
# base64url) to keep false positives down — random ``abc.def.ghi``
# in error text won't match.
#
# Segment-length minimum of 8 keeps us off ``a.b.c``-style noise but
# still catches the smallest realistic JWT. The body and signature
# segments use the canonical base64url alphabet (``-_``); no padding
# because compact JWTs strip it.
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")

# ``Bearer <token>`` — keep the literal keyword so a redacted log
# line still says "this was a bearer header", redact only the token.
# Case-insensitive (some clients normalise differently); the
# preceding boundary keeps us off ``Subearer`` and friends. Token
# minimum length 16 — anything shorter is not a real credential and
# matching it would mangle prose like ``Bearer is required``.
_BEARER_HEADER = re.compile(
    r"(?i)(\bbearer\s+)([A-Za-z0-9._\-+/=]{16,})"
)

# Form-encoded ``session_token=...`` and ``token=...`` values seen
# in Qencode upstream debug strings. The terminator is the next
# ``&`` or end-of-string, matching the form-encoded contract; we
# also stop at whitespace so a sentence ending the value doesn't
# eat the next word. Value minimum 8 chars — short enough to catch
# fake fixtures, long enough to skip ``token=null``.
_FORM_SESSION_TOKEN = re.compile(
    r"(?i)\b(session_token|token)=([A-Za-z0-9._\-+/=]{8,})"
)


def redact_known_secrets(text: str, *, form_tokens: bool = True) -> str:
    """Return ``text`` with all known-secret patterns replaced.

    Idempotent (running twice does the same thing as running once,
    because :data:`REDACTION` itself does not match any pattern).
    Order matters: PEM goes first because its match window can
    contain ``eyJ`` literals in malformed concatenations — redact
    the whole block, then the remaining patterns see a clean
    string. Empty / non-string inputs pass through.

    ``form_tokens`` (default True) applies the ``session_token=`` /
    ``token=`` form-encoded pattern. Usage-analytics JSON blobs pass
    False so a source URL query like ``?token=…`` is kept for debug;
    credential *fields* named ``session_token`` are stripped separately
    in ``usage/payloads.py``.
    """
    if not text:
        return text
    out = _PEM_PRIVATE_KEY.sub(REDACTION, text)
    out = _JWT.sub(REDACTION, out)
    out = _BEARER_HEADER.sub(lambda m: f"{m.group(1)}{REDACTION}", out)
    if form_tokens:
        out = _FORM_SESSION_TOKEN.sub(lambda m: f"{m.group(1)}={REDACTION}", out)
    return out

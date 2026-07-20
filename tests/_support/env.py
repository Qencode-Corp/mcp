"""Test-only environment variables.

Must run before any ``import qencode_mcp`` so ``config.Config()`` sees values.

Key material in tests mirrors production's two trust boundaries:

- **Authorization Server (RS256):** mocked in ``tests._support.auth`` — signs OAuth
  access tokens that ``QencodeTokenVerifier`` validates (client → MCP RS).
- **MCP Resource Server (ES256):** generated here as ``MCP_RS_PRIVATE_KEY_PEM`` — signs
  short-lived portal bridge JWTs (MCP RS → portal). The env var name says ``RS`` but
  production and tests both use ES256; see ``bridge._mint_internal_jwt``.
"""

from __future__ import annotations

import os

from qencode_mcp.keys import generate_es256_keypair


def install_test_env() -> None:
    """Set required env vars for offline tests (idempotent)."""
    if os.environ.get("QENCODE_MCP_TEST_ENV") == "1":
        return

    # Portal-bridge signing key (ES256), not the AS token key (RS256 in auth.py).
    mcp_es256_pem, _jwk = generate_es256_keypair()

    base = "http://127.0.0.1:8080"
    auth = "https://auth.test.local"

    os.environ.update(
        {
            "QENCODE_MCP_TEST_ENV": "1",
            "AS_ISSUER": auth,
            "AS_JWKS_URL": f"{auth}/.well-known/jwks.json",
            "MCP_RESOURCE_URL": base,
            "PORTAL_DERIVE_URL": "https://portal.test.local/internal/mcp/derive-session-token",
            "MCP_RS_PRIVATE_KEY_PEM": mcp_es256_pem,
            "QENCODE_API_BASE": "https://api.test.local",
            "MCP_INSTANCE_ID": "mcp-test",
            "HTTP_HOST": "127.0.0.1",
            "HTTP_PORT": "8080",
        }
    )

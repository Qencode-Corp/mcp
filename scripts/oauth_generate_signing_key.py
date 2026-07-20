#!/usr/bin/env python3
"""Generate an ES256 signing key for the §6.2 portal-internal JWT.

Prints the private key (PEM) and the public JWK. Set the PEM as
MCP_RS_PRIVATE_KEY_PEM in the deployment environment.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from qencode_mcp.keys import generate_es256_keypair  # noqa: E402


def main() -> None:
    pem, jwk = generate_es256_keypair()
    print(pem)
    print()
    print("# Public JWK (for reference; published automatically at /.well-known/jwks.json):")
    print(json.dumps(jwk, indent=2))


if __name__ == "__main__":
    main()

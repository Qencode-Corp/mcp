#!/usr/bin/env python3
"""Generate an ES256 signing key for the §6.2 portal-internal JWT.

Writes the private key (PEM) to ``--out`` (created with mode 0600, refuses to
overwrite) and prints only the public JWK. Without ``--out`` the PEM is NOT
printed unless ``--print-pem`` is passed explicitly. Point
MCP_RS_PRIVATE_KEY_PEM_FILE at the written file in the deployment environment.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from qencode_mcp.keys import generate_es256_keypair  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", help="write the private PEM here (mode 0600, no overwrite)")
    ap.add_argument("--print-pem", action="store_true", help="print the private PEM to stdout")
    args = ap.parse_args()
    if not args.out and not args.print_pem:
        ap.error("pass --out PATH (recommended) or --print-pem")

    pem, jwk = generate_es256_keypair()
    if args.out:
        fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(pem if pem.endswith("\n") else pem + "\n")
        print(f"# Private key written to {args.out} (0600)")
    if args.print_pem:
        print(pem)
        print()
    print("# Public JWK (for reference; published automatically at /.well-known/jwks.json):")
    print(json.dumps(jwk, indent=2))


if __name__ == "__main__":
    main()

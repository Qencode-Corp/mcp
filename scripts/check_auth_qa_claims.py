"""Manual contract check: a live auth-qa access token has the claims we expect.

Why this exists
---------------
We deliberately do *not* run automated L3 tests through the real OAuth path
(no service-account client_credentials grant). The single risk that path
would have caught — auth-qa silently changing the JWT claim layout — is
covered by this script instead, run by hand once a quarter or after any
auth-qa change announcement.

How to use
----------
1. Log in to https://portal-qa.qencode.com in a browser.
2. Open DevTools → Network, refresh, find an XHR with
   ``Authorization: Bearer <jwt>`` and copy the JWT value.
3. Run::

       python scripts/check_auth_qa_claims.py --token "eyJhbGciOi..."
       # or
       export L3_SAMPLE_ACCESS_TOKEN="eyJhbGciOi..."
       python scripts/check_auth_qa_claims.py

4. PASS — our verifier still understands what auth-qa is issuing.
   FAIL — auth-qa changed something; fix ``src/qencode_mcp/auth.py``
   to match the new layout *before* the change rolls out to users.

The token is decoded *without* signature verification: we are only
inspecting structure. Never commit a real access token to the repo.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

import jwt

REQUIRED_TOP = ("iss", "aud", "sub", "exp", "iat", "scope")
REQUIRED_QENCODE = ("project_id", "account_id")
REQUIRED_SCOPES = ("transcoding:read", "transcoding:write")


def _decode_unverified(token: str) -> dict[str, Any]:
    return jwt.decode(token, options={"verify_signature": False, "verify_aud": False})


def _check(label: str, ok: bool, detail: str = "") -> bool:
    mark = "OK  " if ok else "FAIL"
    line = f"  [{mark}] {label}"
    if detail:
        line += f" — {detail}"
    print(line)
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--token",
        help="JWT access token from auth-qa. If omitted, reads L3_SAMPLE_ACCESS_TOKEN.",
    )
    parser.add_argument(
        "--print-claims",
        action="store_true",
        help="Also dump the full decoded payload (helpful for debugging drift).",
    )
    args = parser.parse_args()

    token = args.token or os.environ.get("L3_SAMPLE_ACCESS_TOKEN")
    if not token:
        print("error: pass --token or set L3_SAMPLE_ACCESS_TOKEN", file=sys.stderr)
        return 2

    try:
        claims = _decode_unverified(token)
    except jwt.PyJWTError as e:
        print(f"error: token is not a parseable JWT: {e}", file=sys.stderr)
        return 2

    if args.print_claims:
        print("Decoded payload:")
        print(json.dumps(claims, indent=2, sort_keys=True))
        print()

    print("Asserting claim layout expected by src/qencode_mcp/auth.py:")
    all_ok = True

    for name in REQUIRED_TOP:
        ok = name in claims
        all_ok &= _check(f"top-level claim '{name}' present", ok)

    qencode = claims.get("qencode")
    is_dict = isinstance(qencode, dict)
    all_ok &= _check(
        "claim 'qencode' is a JSON object",
        is_dict,
        detail=type(qencode).__name__ if not is_dict else "",
    )
    if is_dict:
        for name in REQUIRED_QENCODE:
            ok = name in qencode and bool(qencode[name])
            all_ok &= _check(f"qencode.{name} present and non-empty", ok)

    scope_value = claims.get("scope")
    scopes = scope_value.split() if isinstance(scope_value, str) else []
    for required in REQUIRED_SCOPES:
        ok = required in scopes
        all_ok &= _check(
            f"scope contains '{required}'",
            ok,
            detail="(if missing, the test user may need scope re-grant)",
        )

    print()
    if all_ok:
        print("PASS: claim layout matches what QencodeTokenVerifier expects.")
        return 0
    print(
        "FAIL: auth-qa token shape diverged from what our verifier reads.\n"
        "  Update src/qencode_mcp/auth.py (and AccessTokenWithClaims) to "
        "match the new layout BEFORE the change reaches live users."
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

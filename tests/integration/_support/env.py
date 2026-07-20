"""Read & validate L3 environment configuration.

Two-level gating:

1. ``L3_INTEGRATION`` must be ``1`` (otherwise the whole package is skipped
   in ``tests/integration/conftest.py::pytest_collection_modifyitems``).
2. Each required ``L3_*`` var must be set (a missing var also triggers a
   ``pytest.skip`` at fixture-resolution time with a precise message).

We keep the L3 env namespace separate from the production ``AS_ISSUER`` /
``PORTAL_DERIVE_URL`` etc. on purpose: the root ``tests/conftest.py`` injects
test stubs for those into ``os.environ`` *before* ``qencode_mcp.config`` is
imported. L3 then patches the live ``config`` and ``bridge`` module
attributes onto the singleton at fixture-setup time.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _resolve_repo_path(value: str) -> Path:
    """Treat a relative L3_* path as repo-relative; leave absolute paths alone.

    Lets us commit `L3_MCP_RS_PRIVATE_KEY_PEM_FILE=envconf/mcp_qa_rs.pem` to
    env.qa and have it work on every machine where the file sits at
    ``<repo>/envconf/mcp_qa_rs.pem``, regardless of cwd.
    """
    p = Path(value).expanduser()
    return p if p.is_absolute() else _REPO_ROOT / p


@dataclass(frozen=True)
class L3Config:
    """Live QA endpoints and tenant identifiers used by L3."""

    resource_url: str
    as_issuer: str
    as_jwks_url: str
    portal_derive_url: str
    portal_storage_derive_url: str
    qencode_api_base: str
    rs_private_key_pem: str
    user_sub: str
    project_id: str
    account_id: str
    instance_id: str


# Variables required for the *Direct* call path (handler invoked in-process):
#   resource_url, portal_derive_url, qencode_api_base, RS PEM, user_sub, project_id.
# AS issuer / JWKS / OAuth client are only needed for the *HTTP* call path,
# which is marked ``l3_pending_oauth`` and skipped until those land.
REQUIRED_DIRECT = (
    "L3_RESOURCE_URL",
    "L3_PORTAL_DERIVE_URL",
    "L3_QENCODE_API_BASE",
    "L3_USER_SUB",
    "L3_PROJECT_ID",
)


def is_enabled() -> bool:
    return os.environ.get("L3_INTEGRATION") == "1"


def missing_direct_vars() -> list[str]:
    return [name for name in REQUIRED_DIRECT if not os.environ.get(name)]


def _read_pem() -> str:
    inline = os.environ.get("L3_MCP_RS_PRIVATE_KEY_PEM")
    if inline:
        return inline
    path = os.environ.get("L3_MCP_RS_PRIVATE_KEY_PEM_FILE")
    if path:
        resolved = _resolve_repo_path(path)
        with open(resolved) as f:
            return f.read()
    raise RuntimeError(
        "L3 needs either L3_MCP_RS_PRIVATE_KEY_PEM or "
        "L3_MCP_RS_PRIVATE_KEY_PEM_FILE pointing to the ES256 key trusted "
        "by portal-qa (relative paths resolve from the repo root)"
    )


def load() -> L3Config:
    """Build an ``L3Config`` from environment, raising a clear error if anything is missing."""
    missing = missing_direct_vars()
    if missing:
        raise RuntimeError(
            "L3 integration is enabled but the following env vars are unset: "
            + ", ".join(missing)
        )
    resource_url = os.environ["L3_RESOURCE_URL"]
    as_issuer = os.environ.get("L3_AS_ISSUER", "https://auth.qencode.com")
    as_jwks_url = os.environ.get(
        "L3_AS_JWKS_URL", f"{as_issuer.rstrip('/')}/.well-known/jwks.json"
    )
    portal_derive_url = os.environ["L3_PORTAL_DERIVE_URL"]
    # Sibling of the session-token endpoint. Default-derive by swapping the
    # path component so profiles that don't pin it explicitly still work; the
    # portal only moves it if the internal route layout changes.
    portal_storage_derive_url = os.environ.get("L3_PORTAL_STORAGE_DERIVE_URL") or (
        portal_derive_url.replace("derive-session-token", "derive-storage-access")
    )
    return L3Config(
        resource_url=resource_url.rstrip("/"),
        as_issuer=as_issuer,
        as_jwks_url=as_jwks_url,
        portal_derive_url=portal_derive_url,
        portal_storage_derive_url=portal_storage_derive_url,
        qencode_api_base=os.environ["L3_QENCODE_API_BASE"].rstrip("/"),
        rs_private_key_pem=_read_pem(),
        user_sub=os.environ["L3_USER_SUB"],
        project_id=os.environ["L3_PROJECT_ID"],
        account_id=os.environ.get("L3_ACCOUNT_ID", ""),
        instance_id=os.environ.get("L3_INSTANCE_ID", "mcp-l3-tests"),
    )

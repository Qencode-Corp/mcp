"""Eval target profiles (fake local stack vs remote QA/prod MCP)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.yaml"


@dataclass(frozen=True)
class EvalProfile:
    name: str
    description: str
    mcp_url: str
    stack_url: str | None
    seed: bool
    bearer_env: str | None
    server_name: str
    extra_headers: dict[str, str]

    @property
    def is_local_fake(self) -> bool:
        return self.stack_url is not None and self.seed


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected YAML mapping")
    return data


def list_profiles(path: Path = CONFIG_PATH) -> list[str]:
    config = load_config(path)
    profiles = config.get("profiles") or {}
    return sorted(profiles.keys())


def get_profile(name: str, *, path: Path = CONFIG_PATH) -> EvalProfile:
    config = load_config(path)
    profiles = config.get("profiles") or {}
    if name not in profiles:
        known = ", ".join(sorted(profiles.keys())) or "(none)"
        raise KeyError(f"unknown eval profile {name!r}; known: {known}")
    raw = profiles[name]
    if not isinstance(raw, dict):
        raise ValueError(f"profile {name!r}: expected mapping")
    mcp_url = str(raw.get("mcp_url", "")).strip()
    if not mcp_url:
        raise ValueError(f"profile {name!r}: mcp_url is required")
    stack = raw.get("stack_url")
    bearer_env = raw.get("bearer_env")
    extra = raw.get("extra_headers") or {}
    if not isinstance(extra, dict):
        extra = {}
    return EvalProfile(
        name=name,
        description=str(raw.get("description", "")).strip(),
        mcp_url=mcp_url,
        stack_url=str(stack).strip() if stack else None,
        seed=bool(raw.get("seed")),
        bearer_env=str(bearer_env) if bearer_env else None,
        server_name=str(raw.get("server_name", "qencode")),
        extra_headers={str(k): str(v) for k, v in extra.items()},
    )


def default_profile_name(path: Path = CONFIG_PATH) -> str:
    config = load_config(path)
    return str(config.get("default_profile", "fake"))


def resolve_bearer(profile: EvalProfile) -> str:
    """Bearer for MCP RS (not the Anthropic ``CLAUDE_CODE_OAUTH_TOKEN``)."""
    if profile.bearer_env:
        token = os.environ.get(profile.bearer_env, "").strip()
        if not token:
            raise ValueError(
                f"profile {profile.name!r} requires env {profile.bearer_env} "
                "(pre-provisioned Qencode MCP access token)"
            )
        return token
    from evals._support.mcp_local import mint_eval_bearer_token

    return mint_eval_bearer_token()

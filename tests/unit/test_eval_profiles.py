"""L4 eval profiles (fake / qa / prod)."""

from __future__ import annotations

import pytest

from evals._support.profiles import get_profile, list_profiles

pytestmark = pytest.mark.unit


def test_profiles_listed() -> None:
    names = list_profiles()
    assert "fake" in names
    assert "qa" in names


def test_fake_profile_is_local() -> None:
    profile = get_profile("fake")
    assert profile.is_local_fake
    assert profile.mcp_url.endswith("/mcp")
    assert profile.bearer_env is None


def test_qa_profile_is_remote_https() -> None:
    profile = get_profile("qa")
    assert not profile.is_local_fake
    assert profile.mcp_url.startswith("https://")
    assert profile.bearer_env == "EVAL_MCP_BEARER"

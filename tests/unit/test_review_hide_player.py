"""QA-only player-discovery profile regression test."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

_MINIMAL_WIDGET_URI = "ui://widget/qencode-player-review-placeholder.html"
_MINIMAL_CSP_WIDGET_URI = "ui://widget/qencode-player-review-minimal-csp.html"
_MINIMAL_CSP_NO_FRAME_WIDGET_URI = "ui://widget/qencode-player-review-minimal-csp-no-frame.html"
_MINIMAL_CSP_REDIRECT_ONLY_WIDGET_URI = (
    "ui://widget/qencode-player-review-minimal-csp-redirect-only.html"
)
_MINIMAL_CSP_OPENAI_FRAME_ONLY_WIDGET_URI = (
    "ui://widget/qencode-player-review-minimal-csp-openai-frame-only.html"
)
_MINIMAL_CSP_UI_FRAME_ONLY_WIDGET_URI = (
    "ui://widget/qencode-player-review-minimal-csp-ui-frame-only.html"
)

_DISCOVERY_SCRIPT = """
import asyncio
import json

from tests._support.env import install_test_env

install_test_env()

from qencode_mcp.server import mcp


async def main():
    tools = await mcp.list_tools()
    resources = await mcp.list_resources()
    player_tool = next((tool for tool in tools if tool.name == "open_player"), None)
    player_resources = [
        resource
        for resource in resources
        if str(resource.uri).startswith("ui://widget/qencode-player")
    ]
    print(json.dumps({
        "tools": [tool.name for tool in tools],
        "resources": [str(resource.uri) for resource in resources],
        "player_resources": [str(resource.uri) for resource in player_resources],
        "player_resource_meta": player_resources[0].meta if player_resources else None,
        "open_player_meta": player_tool.meta if player_tool else None,
    }))


asyncio.run(main())
"""


def _review_profile_discovery(**profile: str) -> dict[str, object]:
    """Start an isolated server process under one review diagnostic profile."""
    env = os.environ.copy()
    env.update(profile)
    completed = subprocess.run(
        [sys.executable, "-c", _DISCOVERY_SCRIPT],
        cwd=Path(__file__).parents[2],
        env=env,
        capture_output=True,
        check=False,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_review_hide_player_omits_all_player_discovery_surfaces() -> None:
    """The hidden-player profile must omit both the tool and ``ui://`` resources."""
    discovery = _review_profile_discovery(MCP_REVIEW_HIDE_PLAYER="1")
    assert "open_player" not in discovery["tools"]
    assert not any(uri.startswith("ui://widget/qencode-player") for uri in discovery["resources"])


def test_review_player_tool_only_strips_widget_metadata() -> None:
    """The tool-only profile retains the tool but removes its widget surface."""
    discovery = _review_profile_discovery(
        MCP_REVIEW_HIDE_PLAYER="0",
        MCP_REVIEW_PLAYER_TOOL_ONLY="1",
        MCP_REVIEW_PLAYER_MINIMAL_UI="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY="0",
    )
    assert "open_player" in discovery["tools"]
    assert discovery["open_player_meta"] is None
    assert not any(uri.startswith("ui://widget/qencode-player") for uri in discovery["resources"])


def test_review_player_minimal_ui_keeps_only_a_static_template() -> None:
    """The minimal-UI profile must advertise one template without CSP metadata."""
    discovery = _review_profile_discovery(
        MCP_REVIEW_HIDE_PLAYER="0",
        MCP_REVIEW_PLAYER_TOOL_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI="1",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY="0",
    )
    assert "open_player" in discovery["tools"]
    assert discovery["open_player_meta"] == {
        "ui": {"resourceUri": _MINIMAL_WIDGET_URI},
        "openai/outputTemplate": _MINIMAL_WIDGET_URI,
    }
    assert discovery["player_resources"] == [_MINIMAL_WIDGET_URI]
    assert discovery["player_resource_meta"] is None


def test_review_player_minimal_ui_with_production_csp_keeps_metadata() -> None:
    """The CSP profile must differ only by the player resource metadata."""
    discovery = _review_profile_discovery(
        MCP_REVIEW_HIDE_PLAYER="0",
        MCP_REVIEW_PLAYER_TOOL_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP="1",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY="0",
    )
    assert "open_player" in discovery["tools"]
    assert discovery["open_player_meta"] == {
        "ui": {"resourceUri": _MINIMAL_CSP_WIDGET_URI},
        "openai/outputTemplate": _MINIMAL_CSP_WIDGET_URI,
    }
    assert discovery["player_resources"] == [_MINIMAL_CSP_WIDGET_URI]
    resource_meta = discovery["player_resource_meta"]
    assert resource_meta is not None
    assert "openai/widgetCSP" in resource_meta
    assert "frame_domains" not in resource_meta["openai/widgetCSP"]
    assert resource_meta["openai/widgetCSP"]["redirect_domains"]
    assert "frameDomains" not in resource_meta["ui"]["csp"]


def test_review_player_minimal_ui_without_frame_metadata() -> None:
    """The no-frame CSP profile must retain origins and blob without frames."""
    discovery = _review_profile_discovery(
        MCP_REVIEW_HIDE_PLAYER="0",
        MCP_REVIEW_PLAYER_TOOL_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME="1",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY="0",
    )
    assert discovery["open_player_meta"] == {
        "ui": {"resourceUri": _MINIMAL_CSP_NO_FRAME_WIDGET_URI},
        "openai/outputTemplate": _MINIMAL_CSP_NO_FRAME_WIDGET_URI,
    }
    assert discovery["player_resources"] == [_MINIMAL_CSP_NO_FRAME_WIDGET_URI]
    resource_meta = discovery["player_resource_meta"]
    assert resource_meta is not None
    chatgpt_csp = resource_meta["openai/widgetCSP"]
    ui_csp = resource_meta["ui"]["csp"]
    assert "frame_domains" not in chatgpt_csp
    assert "redirect_domains" not in chatgpt_csp
    assert "frameDomains" not in ui_csp
    assert "blob:" in ui_csp["connectDomains"]
    assert chatgpt_csp["connect_domains"]


def test_review_player_minimal_ui_with_redirect_but_no_frame_metadata() -> None:
    """The redirect-only profile must isolate OpenAI's redirect declaration."""
    discovery = _review_profile_discovery(
        MCP_REVIEW_HIDE_PLAYER="0",
        MCP_REVIEW_PLAYER_TOOL_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY="1",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY="0",
    )
    assert discovery["open_player_meta"] == {
        "ui": {"resourceUri": _MINIMAL_CSP_REDIRECT_ONLY_WIDGET_URI},
        "openai/outputTemplate": _MINIMAL_CSP_REDIRECT_ONLY_WIDGET_URI,
    }
    assert discovery["player_resources"] == [_MINIMAL_CSP_REDIRECT_ONLY_WIDGET_URI]
    resource_meta = discovery["player_resource_meta"]
    assert resource_meta is not None
    chatgpt_csp = resource_meta["openai/widgetCSP"]
    ui_csp = resource_meta["ui"]["csp"]
    assert "frame_domains" not in chatgpt_csp
    assert chatgpt_csp["redirect_domains"]
    assert "frameDomains" not in ui_csp
    assert "blob:" in ui_csp["connectDomains"]
    assert chatgpt_csp["connect_domains"]


def test_review_player_minimal_ui_with_openai_frame_only() -> None:
    """The OpenAI-frame profile must isolate the legacy iframe declaration."""
    discovery = _review_profile_discovery(
        MCP_REVIEW_HIDE_PLAYER="0",
        MCP_REVIEW_PLAYER_TOOL_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY="1",
    )
    assert discovery["open_player_meta"] == {
        "ui": {"resourceUri": _MINIMAL_CSP_OPENAI_FRAME_ONLY_WIDGET_URI},
        "openai/outputTemplate": _MINIMAL_CSP_OPENAI_FRAME_ONLY_WIDGET_URI,
    }
    assert discovery["player_resources"] == [_MINIMAL_CSP_OPENAI_FRAME_ONLY_WIDGET_URI]
    resource_meta = discovery["player_resource_meta"]
    assert resource_meta is not None
    chatgpt_csp = resource_meta["openai/widgetCSP"]
    ui_csp = resource_meta["ui"]["csp"]
    assert chatgpt_csp["frame_domains"]
    assert chatgpt_csp["redirect_domains"]
    assert "frameDomains" not in ui_csp
    assert "blob:" in ui_csp["connectDomains"]
    assert chatgpt_csp["connect_domains"]


def test_review_player_minimal_ui_with_standard_frame_only() -> None:
    """The UI-frame profile must isolate the standard iframe declaration."""
    discovery = _review_profile_discovery(
        MCP_REVIEW_HIDE_PLAYER="0",
        MCP_REVIEW_PLAYER_TOOL_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY="0",
        MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY="1",
    )
    assert discovery["open_player_meta"] == {
        "ui": {"resourceUri": _MINIMAL_CSP_UI_FRAME_ONLY_WIDGET_URI},
        "openai/outputTemplate": _MINIMAL_CSP_UI_FRAME_ONLY_WIDGET_URI,
    }
    assert discovery["player_resources"] == [_MINIMAL_CSP_UI_FRAME_ONLY_WIDGET_URI]
    resource_meta = discovery["player_resource_meta"]
    assert resource_meta is not None
    chatgpt_csp = resource_meta["openai/widgetCSP"]
    ui_csp = resource_meta["ui"]["csp"]
    assert "frame_domains" not in chatgpt_csp
    assert "redirect_domains" not in chatgpt_csp
    assert ui_csp["frameDomains"]
    assert "blob:" in ui_csp["connectDomains"]
    assert chatgpt_csp["connect_domains"]

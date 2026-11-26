"""L2: live-stream ids are rejected by the tool schema before any portal call (QCD-5430).

The portal pastes stream_id / playback_id / target_id into live API URL paths;
httpx collapses "../" client-side, so a crafted id could retarget the request.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from qencode_mcp.server.app import mcp

pytestmark = pytest.mark.unit

_ID_FIELDS = {
    "get_live_stream": ("stream_id",),
    "update_live_stream": ("stream_id",),
    "delete_live_stream": ("stream_id",),
    "start_live_stream": ("stream_id",),
    "stop_live_stream": ("stream_id",),
    "get_live_stream_key": ("stream_id",),
    "add_playback_id": ("stream_id",),
    "remove_playback_id": ("stream_id", "playback_id"),
    "add_simulcast_target": ("stream_id",),
    "remove_simulcast_target": ("stream_id", "target_id"),
    "get_live_stream_health": ("stream_id",),
}

_BAD = ["x/../../../victim", "../victim", "..", "%2e%2e%2fvictim", "a/b", "a.b", "a?b", "a#b", "a b", "x" * 65]


# Other required args, so a failure can only come from the id field.
_EXTRA = {
    "add_playback_id": {"policy": "public"},
    "add_simulcast_target": {"simulcast_url": "rtmp://a.rtmp.youtube.com/live2"},
}


def _args(tool: str, field: str, value: str) -> dict[str, str]:
    args = {**_EXTRA.get(tool, {}), **{f: "ok_1" for f in _ID_FIELDS[tool]}}
    args[field] = value
    return args


@pytest.mark.parametrize("tool,field", [(t, f) for t, fs in _ID_FIELDS.items() for f in fs])
@pytest.mark.parametrize("bad", _BAD)
def test_bad_live_ids_rejected_by_schema(tool: str, field: str, bad: str) -> None:
    arg_model = mcp._tool_manager.get_tool(tool).fn_metadata.arg_model
    with pytest.raises(ValidationError) as ei:
        arg_model.model_validate(_args(tool, field, bad))
    assert {e["loc"][0] for e in ei.value.errors()} == {field}


@pytest.mark.parametrize("tool,field", [(t, f) for t, fs in _ID_FIELDS.items() for f in fs])
@pytest.mark.parametrize("good", ["st1", "a-B_9", "0f0e2c1a-6b1d-4c2a-9a55-0d6b8f0f1b2c", "x" * 64])
def test_plain_live_ids_accepted(tool: str, field: str, good: str) -> None:
    arg_model = mcp._tool_manager.get_tool(tool).fn_metadata.arg_model
    arg_model.model_validate(_args(tool, field, good))

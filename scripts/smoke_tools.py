"""End-to-end smoke test of the MCP tool functions.

Invokes the same async functions the MCP server exposes, against the live
Qencode API. Uses a small public sample.
"""

import asyncio
import json

from qencode_mcp.server import get_job_status, transcode_video, wait_for_job


async def main() -> None:
    submission = await transcode_video(
        source="https://download.samplelib.com/mp4/sample-5s.mp4",
        outputs=[{"output": "mp4", "video_codec": "libx264", "size": "320x240"}],
    )
    print("submitted:", json.dumps(submission, indent=2))

    snap = await get_job_status(submission["task_token"])
    print("status snapshot:", snap.get("status"), "percent=", snap.get("percent"))

    final = await wait_for_job(submission["task_token"], timeout_seconds=300, poll_interval=5)
    keys = ("status", "percent", "error", "error_description")
    print("final:", json.dumps({k: final.get(k) for k in keys}, indent=2))
    for v in final.get("videos") or []:
        print(" -> output:", v.get("url"))


if __name__ == "__main__":
    asyncio.run(main())

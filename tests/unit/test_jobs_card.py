"""Unit tests for the jobs-list widget row mapping."""

from __future__ import annotations

import pytest

from qencode_mcp.server.jobs_card import (
    card_from_status,
    cards_from_statuses,
    format_duration,
    format_size_mb,
    needs_master_detail,
    next_from_jobs,
    normalize_job_status,
    portal_origin_for_resource,
)

pytestmark = pytest.mark.unit


def test_normalize_job_status_aliases() -> None:
    assert normalize_job_status("processing") == "encoding"
    assert normalize_job_status("FAILED") == "error"
    assert normalize_job_status("completed") == "completed"


def test_format_duration_and_size() -> None:
    assert format_duration("5.759") == "00:00:05"
    assert format_duration(58) == "00:00:58"
    assert format_duration(3661) == "01:01:01"
    assert format_duration(None) == ""
    assert format_size_mb("7.8") == "7.8 MB"
    assert format_size_mb("2.71626") == "2.7 MB"
    assert format_size_mb(150) == "150.0 MB"
    assert format_size_mb(0.01) == "10.2 KB"
    assert format_size_mb(None) == ""


def test_card_from_completed_status_collects_outputs() -> None:
    row = card_from_status(
        "tok-1",
        {
            "status": "completed",
            "percent": 100,
            "duration": "58",
            "source_size": "7.8",
            "videos": [
                {
                    "url": "https://storage.qencode.com/out/tok-1/video.mp4",
                    "size": "0.545",
                }
            ],
            "texts": [],
            "warnings": [],
        },
    )
    assert row["id"] == "tok-1"
    assert row["status"] == "completed"
    assert row["len"] == "00:00:58"
    assert row["size"] == "558.1 KB"
    assert row["fmt"] == "MP4 (H.264)"
    assert row["kind"] == "Video"
    assert row["expire"] == ""
    assert row["outputs"] == [
        {
            "format": "MP4 (H.264)",
            "url": "https://storage.qencode.com/out/tok-1/video.mp4",
            "size": "558.1 KB",
        }
    ]


def test_card_from_error_status_keeps_only_error_text() -> None:
    row = card_from_status(
        "tok-err",
        {
            "status": "error",
            "error": 1,
            "error_description": "Source download failed: HTTP 403",
            "duration": "5.055",
            "source_size": "1.0761",
            "warnings": [{"message": "Signed URL may have expired."}],
            "videos": [
                {
                    "url": None,
                    "size": "0.399229",
                    "duration": "5.086",
                    "output_format": "mp4",
                }
            ],
        },
    )
    assert row["status"] == "error"
    assert row["error"] == "Source download failed: HTTP 403"
    assert row["warning"] == ""
    assert row["len"] == ""
    assert row["size"] == ""
    assert row["fmt"] == ""
    assert row["kind"] == ""
    assert row["outputs"] == []
    assert row["percent"] is None


def test_card_from_missing_status_is_an_error_row() -> None:
    row = card_from_status("missing", None)
    assert row["status"] == "error"
    assert "not found" in row["error"].lower()


def test_card_from_unknown_token_stub_is_an_error_row() -> None:
    """QA ``/v1/status`` for a made-up token is a dict with no ``status``."""
    stub = {
        "status_url": "https://api-qa.qencode.com/v1/status",
        "videos": [],
        "images": [],
        "audios": [],
        "texts": [],
        "warnings": [],
    }
    row = card_from_status("bhje6d234f24677c58a262f36b395fc2", stub)
    assert row["status"] == "error"
    assert "not found" in row["error"].lower()
    assert row["outputs"] == []
    assert needs_master_detail(stub) is False


def test_explicit_queued_status_is_not_an_unknown_stub() -> None:
    row = card_from_status(
        "tok",
        {"status": "queued", "percent": 0, "videos": [], "status_url": "https://m/v1/status"},
    )
    assert row["status"] == "queued"


def test_error_flag_promotes_encoding_row() -> None:
    row = card_from_status(
        "tok",
        {"status": "encoding", "error": 1, "error_description": "boom"},
    )
    assert row["status"] == "error"
    assert row["error"] == "boom"


def test_error_flag_promotes_completed_row() -> None:
    """Compact /v1/status can say completed + error:1 on a download failure."""
    row = card_from_status(
        "tok",
        {
            "status": "completed",
            "percent": 0,
            "error": 1,
            "error_description": "Download error: maximum number of attempts reached 3",
            "duration": 0,
            "videos": [],
        },
    )
    assert row["status"] == "error"
    assert "maximum number of attempts" in row["error"]
    assert row["len"] == ""
    assert row["outputs"] == []


def test_warning_string_and_audio_fmt() -> None:
    row = card_from_status(
        "tok",
        {
            "status": "completed",
            "audios": [{"url": "https://cdn.qencode.com/out.mp3"}],
            "warnings": ["consider a lower bitrate"],
        },
    )
    assert row["fmt"] == "MP3"
    assert row["kind"] == "Audio"
    assert row["warning"] == "consider a lower bitrate"


def test_cards_from_statuses_preserves_order_and_skips_http() -> None:
    rows = cards_from_statuses(
        ["a", "b"],
        {
            "a": {
                "status": "encoding",
                "percent": 40,
                "videos": [{"url": "http://insecure.example/out.mp4"}],
            },
            "b": {
                "status": "completed",
                "videos": [
                    {"url": "https://cdn.qencode.com/a.mp4"},
                    {"url": "https://cdn.qencode.com/master.m3u8"},
                ],
            },
        },
    )
    assert [r["id"] for r in rows] == ["a", "b"]
    assert rows[0]["status"] == "encoding"
    assert rows[0]["outputs"] == []
    assert rows[1]["fmt"] == "MP4 (H.264) + HLS playlist"
    assert rows[1]["kind"] == "Video"
    assert len(rows[1]["outputs"]) == 2


def test_card_size_is_output_not_source() -> None:
    """Portal Size is ``videos[].size``, not top-level ``source_size``."""
    row = card_from_status(
        "tok",
        {
            "status": "completed",
            "source_size": "2.71626",
            "videos": [
                {"url": "https://cdn.qencode.com/a.mp4", "size": "0.4"},
                {"url": "https://cdn.qencode.com/b.mp4", "size": "0.15"},
            ],
        },
    )
    assert row["size"] == "563.2 KB"


def test_card_size_skips_zero_and_source_only() -> None:
    source_only = card_from_status(
        "tok",
        {"status": "encoding", "source_size": "7.8", "videos": []},
    )
    assert source_only["size"] == ""
    metadata = card_from_status(
        "tok",
        {
            "status": "completed",
            "source_size": "2.7",
            "videos": [
                {
                    "url": "https://cdn.qencode.com/meta.json",
                    "size": "0",
                    "output_format": "metadata",
                }
            ],
        },
    )
    assert metadata["size"] == ""
    assert metadata["kind"] == "Text"
    assert metadata["fmt"] == "Metadata"
    audio = card_from_status(
        "tok",
        {
            "status": "completed",
            "audios": [{"url": "https://cdn.qencode.com/out.mp3", "size": "1.25"}],
        },
    )
    assert audio["size"] == "1.2 MB"


def test_card_expire_only_for_temp_storage() -> None:
    temp = card_from_status(
        "tok",
        {
            "status": "completed",
            "videos": [
                {
                    "url": "https://storage.qencode.com/a.mp4",
                    "size": "0.5",
                    "storage": {
                        "type": "local",
                        "expire": "2026-09-01 12:38:21",
                        "zip": {"bucket": "qencode-temp-nyc3"},
                    },
                }
            ],
        },
    )
    assert temp["expire"] == "2026-09-01 12:38:21"
    durable = card_from_status(
        "tok",
        {
            "status": "completed",
            "videos": [
                {
                    "url": "https://cdn.example.com/kept.mp4",
                    "size": "0.5",
                    "storage": {
                        "type": "s3",
                        "expire": "2026-09-01 12:38:21",
                        "host": "us-west.s3.qencode.com",
                    },
                }
            ],
        },
    )
    assert durable["expire"] == ""
    no_storage = card_from_status(
        "tok",
        {
            "status": "completed",
            "videos": [{"url": "https://cdn.qencode.com/a.mp4", "size": "0.5"}],
        },
    )
    assert no_storage["expire"] == ""
    earliest = card_from_status(
        "tok",
        {
            "status": "completed",
            "videos": [
                {
                    "url": "https://storage.qencode.com/a.mp4",
                    "storage": {"type": "local", "expire": "2026-09-02 00:00:00"},
                },
                {
                    "url": "https://storage.qencode.com/b.mp4",
                    "storage": {"type": "local", "expire": "2026-09-01 10:00:00"},
                },
            ],
        },
    )
    assert earliest["expire"] == "2026-09-01 10:00:00"
    temp_via_bucket = card_from_status(
        "tok",
        {
            "status": "completed",
            "texts": [
                {
                    "url": "https://storage.qencode.com/t.json",
                    "storage": {
                        "expire": "2026-09-01 08:00:00",
                        "zip": {"bucket": "qencode-temp-sfo2"},
                    },
                }
            ],
        },
    )
    assert temp_via_bucket["expire"] == "2026-09-01 08:00:00"


def test_portal_origin_follows_mcp_host() -> None:
    assert portal_origin_for_resource("https://mcp-qa.qencode.com") == (
        "https://portal-qa.qencode.com"
    )
    assert portal_origin_for_resource("https://mcp.qencode.com/mcp") == (
        "https://portal.qencode.com"
    )
    assert portal_origin_for_resource("https://mcp-stage.qencode.com") == (
        "https://portal-stage.qencode.com"
    )
    assert portal_origin_for_resource("http://localhost:8080") == (
        "https://portal.qencode.com"
    )


def test_card_portal_url_uses_origin() -> None:
    row = card_from_status(
        "abfb861f509227e0f27826789878135b",
        {"status": "completed", "videos": []},
        portal_origin="https://portal-qa.qencode.com",
    )
    assert row["portal_url"] == (
        "https://portal-qa.qencode.com/my_encodings/abfb861f509227e0f27826789878135b"
    )
    blank = card_from_status("tok", {"status": "queued"})
    assert blank["portal_url"] == ""


def test_card_kind_from_output_format() -> None:
    ai = card_from_status(
        "tok",
        {
            "status": "completed",
            "texts": [
                {
                    "url": "https://cdn.qencode.com/ai_detection.json",
                    "output_format": "ai_detection",
                }
            ],
        },
    )
    assert ai["kind"] == "Text"
    assert ai["fmt"] == "AI Detection"
    mixed = card_from_status(
        "tok",
        {
            "status": "completed",
            "videos": [{"url": "https://cdn.qencode.com/a.mp4"}],
            "audios": [{"url": "https://cdn.qencode.com/a.mp3"}],
        },
    )
    assert mixed["kind"] == "Mixed"
    assert mixed["fmt"] == "MP4 (H.264) + MP3"
    poster = card_from_status(
        "tok",
        {
            "status": "completed",
            "images": [
                {
                    "url": "https://cdn.qencode.com/poster.jpg",
                    "output_format": "smart_thumbnail",
                }
            ],
        },
    )
    assert poster["kind"] == "Image"
    assert poster["fmt"] == "Smart thumbnail"


def test_needs_master_detail_for_inflight_and_completed_stubs() -> None:
    completed_with_url = {
        "status": "completed",
        "error": 0,
        "videos": [{"url": "https://cdn.qencode.com/a.mp4"}],
        "status_url": "https://master.example/v1/status",
    }
    assert needs_master_detail(completed_with_url) is False
    assert needs_master_detail(
        {"status": "completed", "error": 0, "videos": [], "status_url": "https://m/v1/status"}
    ) is True
    assert needs_master_detail(
        {"status": "encoding", "error": 0, "videos": [], "status_url": "https://m/v1/status"}
    ) is True
    assert needs_master_detail({"status": "queued"}) is False
    assert needs_master_detail(
        {"status_url": "https://api-qa.qencode.com/v1/status", "videos": []}
    ) is False
    assert needs_master_detail({"status": "encoding", "error": 0, "videos": []}) is False
    assert needs_master_detail(
        {
            "status": "completed",
            "error": 1,
            "error_description": "save failed",
            "videos": [{"url": None, "size": "0.4"}],
        }
    ) is False
    assert needs_master_detail(None) is False
    assert needs_master_detail(
        {
            "status": "completed",
            "error": 0,
            "audios": [{"url": "https://cdn.qencode.com/a.mp3"}],
        }
    ) is False


def test_next_from_jobs_playable_mp4() -> None:
    row = card_from_status(
        "tok-mp4",
        {
            "status": "completed",
            "videos": [{"url": "https://storage.qencode.com/out/tok-mp4/video.mp4"}],
        },
    )
    hint = next_from_jobs([row])
    assert hint is not None
    assert "tok-mp4" in hint
    assert "open_player" in hint
    assert "https://storage.qencode.com/out/tok-mp4/video.mp4" in hint
    assert "player is in the tool result above" in hint
    assert "fetch_job_result" not in hint


def test_next_from_jobs_hls_and_json() -> None:
    video = card_from_status(
        "tok-hls",
        {
            "status": "completed",
            "videos": [{"url": "https://cdn.qencode.com/out/master.m3u8"}],
        },
    )
    analysis = card_from_status(
        "tok-vi",
        {
            "status": "completed",
            "texts": [
                {
                    "url": "https://cdn.qencode.com/out/categorization.json",
                    "output": "video_intelligence",
                }
            ],
        },
    )
    hint = next_from_jobs([video, analysis])
    assert hint is not None
    lines = hint.split("\n")
    assert len(lines) == 2
    assert "open_player" in lines[0] and "master.m3u8" in lines[0]
    assert "fetch_job_result" in lines[1] and "categorization.json" in lines[1]


def test_next_from_jobs_stt_lists_each_result_file() -> None:
    row = card_from_status(
        "tok-stt",
        {
            "status": "completed",
            "texts": [
                {
                    "url": "https://cdn.qencode.com/out/transcript.txt",
                    "output": "speech_to_text",
                },
                {
                    "url": "https://cdn.qencode.com/out/timestamps.json",
                    "output": "speech_to_text",
                },
            ],
        },
    )
    hint = next_from_jobs([row])
    assert hint is not None
    assert "fetch_job_result" in hint
    assert "transcript.txt" in hint
    assert "timestamps.json" in hint
    assert "each of these URLs" in hint


def test_card_joins_text_folder_with_storage_names() -> None:
    """video_intelligence / STT ``texts[].url`` is a folder; files are in names."""
    vi = card_from_status(
        "tok-vi",
        {
            "status": "completed",
            "texts": [
                {
                    "url": (
                        "https://storage-nyc3.qencode.com/"
                        "2312046384614d5fa8045bd9b52df4b7/video_intelligence/1-0"
                    ),
                    "output": "video_intelligence",
                    "size": "0.01",
                    "storage": {
                        "type": "local",
                        "names": {
                            "json": "description.json",
                            "categories": "categorization.json",
                        },
                    },
                }
            ],
        },
    )
    assert [item["url"] for item in vi["outputs"]] == [
        "https://storage-nyc3.qencode.com/"
        "2312046384614d5fa8045bd9b52df4b7/video_intelligence/1-0/description.json",
        "https://storage-nyc3.qencode.com/"
        "2312046384614d5fa8045bd9b52df4b7/video_intelligence/1-0/categorization.json",
    ]
    assert all(item["format"] == "Video Intelligence" for item in vi["outputs"])
    hint = next_from_jobs([vi])
    assert hint is not None
    assert "description.json" in hint
    assert "categorization.json" in hint
    assert hint.count("fetch_job_result") == 1
    assert "/1-0\n" not in hint and not hint.rstrip().endswith("/1-0")

    stt = card_from_status(
        "tok-stt-folder",
        {
            "status": "completed",
            "texts": [
                {
                    "url": "https://cdn.qencode.com/stt/1-0",
                    "output": "speech_to_text",
                    "storage": {
                        "names": {
                            "txt": "transcript.txt",
                            "json": "timestamps.json",
                            "srt": "subtitles.srt",
                            "vtt": "subtitles.vtt",
                        }
                    },
                }
            ],
        },
    )
    assert {item["url"].rsplit("/", 1)[-1] for item in stt["outputs"]} == {
        "transcript.txt",
        "timestamps.json",
        "subtitles.srt",
        "subtitles.vtt",
    }


def test_card_does_not_join_unsafe_or_missing_text_names() -> None:
    poisoned = card_from_status(
        "tok",
        {
            "status": "completed",
            "texts": [
                {
                    "url": "https://cdn.qencode.com/vi/1-0",
                    "output": "video_intelligence",
                    "storage": {
                        "names": {
                            "json": "../description.json",
                            "other": "https://evil.example/x.json",
                            "nested": "foo/description.json",
                        }
                    },
                }
            ],
        },
    )
    assert poisoned["outputs"] == []

    already_file = card_from_status(
        "tok",
        {
            "status": "completed",
            "texts": [
                {
                    "url": "https://cdn.qencode.com/ai_detection.json",
                    "output": "ai_detection",
                    "storage": {"names": {"json": "ai_detection.json"}},
                }
            ],
        },
    )
    assert already_file["outputs"] == [
        {
            "format": "AI Detection",
            "url": "https://cdn.qencode.com/ai_detection.json",
            "size": "",
        }
    ]

    mp4 = card_from_status(
        "tok",
        {
            "status": "completed",
            "videos": [{"url": "https://cdn.qencode.com/a.mp4"}],
        },
    )
    assert mp4["outputs"][0]["url"] == "https://cdn.qencode.com/a.mp4"


def test_card_ignores_video_intelligence_search_size() -> None:
    """VI search ``texts[].size`` is the source video, not search.json."""
    row = card_from_status(
        "tok-search",
        {
            "status": "completed",
            "source_size": "0",
            "videos": [
                {
                    "url": "https://cdn.qencode.com/a.mp4",
                    "size": "0.5",
                }
            ],
            "texts": [
                {
                    "url": (
                        "https://storage-nyc3.qencode.com/tok/video_intelligence/4-0"
                    ),
                    "output": "video_intelligence",
                    "size": "13.2854",
                    "duration": "60.0004",
                    "meta": {"mode": "search"},
                    "storage": {"names": {"json": "search.json"}},
                }
            ],
        },
    )
    assert row["size"] == "512.0 KB"
    search = next(
        item
        for item in row["outputs"]
        if item["url"].endswith("search.json")
    )
    assert search["size"] == ""


def test_next_from_jobs_skips_inflight_error_audio_thumbnail() -> None:
    encoding = card_from_status(
        "tok-enc",
        {
            "status": "encoding",
            "percent": 40,
            "videos": [{"url": "https://cdn.qencode.com/premature.mp4"}],
        },
    )
    failed = card_from_status(
        "tok-err",
        {
            "status": "error",
            "error": 1,
            "error_description": "failed",
            "videos": [{"url": "https://cdn.qencode.com/leftover.mp4"}],
        },
    )
    audio = card_from_status(
        "tok-mp3",
        {"status": "completed", "audios": [{"url": "https://cdn.qencode.com/a.mp3"}]},
    )
    thumb = card_from_status(
        "tok-jpg",
        {"status": "completed", "images": [{"url": "https://cdn.qencode.com/a.jpg"}]},
    )
    assert next_from_jobs([encoding, failed, audio, thumb]) is None
    assert next_from_jobs([]) is None

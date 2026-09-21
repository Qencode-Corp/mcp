"""L2: safe arg descriptors — extraction + no-raw-leak guard (QCD-4520)."""

from __future__ import annotations

import pytest

from qencode_mcp.usage.descriptors import (
    SafeArgDescriptors,
    extract_descriptors,
    hash_arguments,
)

pytestmark = pytest.mark.unit


def test_hash_arguments_stable_and_order_independent() -> None:
    a = {"source": "https://x/in.mp4", "outputs": [{"output": "mp4"}]}
    b = {"outputs": [{"output": "mp4"}], "source": "https://x/in.mp4"}
    h = hash_arguments(a)
    assert len(h) == 64  # SHA-256 hex
    assert h == hash_arguments(b)  # key order does not change the digest
    assert h != hash_arguments({"source": "https://x/other.mp4"})
    # The raw values never appear in the digest.
    assert "in.mp4" not in h


@pytest.mark.parametrize("arguments", [None, {}])
def test_hash_arguments_empty(arguments) -> None:
    assert hash_arguments(arguments) == ""


def test_hash_arguments_never_raises_on_exotic_value() -> None:
    assert hash_arguments({"x": object()}) != ""  # default=str keeps it going


def test_transcode_video_basic() -> None:
    d = extract_descriptors(
        "transcode_video",
        {
            "source": "https://example.com/in.mp4",
            "outputs": [
                {"output": "mp4", "destination": {"url": "s3://bucket/out.mp4"}},
                {"output": "thumbnails"},
            ],
        },
    )
    assert d.output_formats == ["mp4", "thumbnails"]
    assert d.rendition_count == 2
    assert d.encoder_version == 2
    assert d.source_scheme == "https"
    assert d.has_destination == 1


def test_mp4_ladder_dedupes_formats_counts_renditions() -> None:
    d = extract_descriptors(
        "transcode_video",
        {
            "source": "s3://in/clip.mp4",
            "outputs": [
                {"output": "mp4", "resolution": 720},
                {"output": "mp4", "resolution": 1080},
                {"output": "mp4", "resolution": 480},
            ],
        },
    )
    assert d.output_formats == ["mp4"]
    assert d.rendition_count == 3
    assert d.source_scheme == "s3"
    assert d.has_destination == 0


def test_vmaf_derives_encoder_version_1() -> None:
    d = extract_descriptors(
        "transcode_video",
        {"source": "https://a", "outputs": [{"output": "vmaf", "distorted": "https://b"}]},
    )
    assert d.encoder_version == 1


def test_start_encode2_raw_wrapped_abr_counts_streams() -> None:
    d = extract_descriptors(
        "start_encode2_raw",
        {
            "query": {
                "query": {
                    "source": "tus:abc-123",
                    "encoder_version": 2,
                    "format": [
                        {
                            "output": "advanced_hls",
                            "destination": {"url": "s3://x"},
                            "stream": [
                                {"resolution": 480},
                                {"resolution": 720},
                                {"resolution": 1080},
                            ],
                        }
                    ],
                }
            }
        },
    )
    assert d.output_formats == ["advanced_hls"]
    assert d.rendition_count == 3
    assert d.encoder_version == 2
    assert d.source_scheme == "tus"
    assert d.has_destination == 1


def test_start_encode2_raw_inner_form_derives_version() -> None:
    d = extract_descriptors(
        "start_encode2_raw",
        {"query": {"source": "https://a", "format": [{"output": "webm"}]}},
    )
    assert d.output_formats == ["webm"]
    assert d.encoder_version == 2


@pytest.mark.parametrize("tool", ["get_job_status", "wait_for_job", "search_qencode_docs"])
def test_non_submission_tools_empty(tool) -> None:
    args = {"task_token": "secret", "query": "hls"}
    assert extract_descriptors(tool, args) == SafeArgDescriptors()


@pytest.mark.parametrize(
    "arguments",
    [
        {"source": 123, "outputs": "nope"},
        {},
        None,
    ],
)
def test_malformed_arguments_yield_empty(arguments) -> None:
    assert extract_descriptors("transcode_video", arguments) == SafeArgDescriptors()


def test_entry_without_output_key_never_raises() -> None:
    """A parseable-but-typeless entry produces no format types, but must not raise."""
    d = extract_descriptors("transcode_video", {"outputs": [{"no_output_key": 1}]})
    assert isinstance(d, SafeArgDescriptors)
    assert d.output_formats == []
    assert d.rendition_count == 1  # one entry, counted as a single rendition


def test_no_raw_url_or_token_leaks_into_descriptors() -> None:
    """The full source URL / destination must never appear in any descriptor field."""
    secret_url = "https://user:pass@example.com/secret-token-abc123/in.mp4?sig=deadbeef"
    dest = "s3://private-bucket/keys/leak.mp4"
    d = extract_descriptors(
        "transcode_video",
        {"source": secret_url, "outputs": [{"output": "mp4", "destination": {"url": dest}}]},
    )
    blob = repr(d)
    assert secret_url not in blob
    assert dest not in blob
    assert "deadbeef" not in blob
    assert d.source_scheme == "https"  # only the scheme survives
    assert d.has_destination == 1  # only the presence flag survives

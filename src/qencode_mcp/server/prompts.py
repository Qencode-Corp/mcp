"""MCP prompt templates — slash-commandable workflows for common feature flows.

Each prompt emits a `UserMessage` that primes the agent to read the canonical
recipe resource and submit the job via `start_encode2_raw`.
"""

from __future__ import annotations

from mcp.server.mcpserver.prompts.base import Message, UserMessage

from .app import mcp


def _prompt_with_recipe(recipe_slug: str, user_intent: str) -> list[Message]:
    """Emit a Message that primes the agent to read the recipe and act."""
    return [
        UserMessage(
            f"{user_intent}\n\n"
            f"Read the recipe at resource URI `qencode://recipe/{recipe_slug}` for the "
            f"canonical JSON shape and customization notes. Apply the composition "
            f"defaults from this server's instructions. Compose the `{{\"query\": "
            f"{{...}}}}` payload and submit via the `start_encode2_raw` tool.\n\n"
            f"A `destination.url` must be a Qencode Media Storage URL "
            f"(`{{destination_prefix}}/...` from `list_buckets`) with no `key` or "
            f"`secret`; with no destination, omit it. If the destination above is "
            f"anything else (AWS, R2, Azure, FTP, a presigned URL), tell the user "
            f"this connector writes only to Media Storage and do not ask for "
            f"credentials. A `callback_url` must be a public `https://` URL.\n\n"
            f"After submit, in the SAME reply call `list_jobs` with the new "
            f"`task_token`. If the job is already Done with a playable video URL "
            f"(mp4/webm/HLS/DASH), also call `open_player`. If the deliverable is "
            f"a json/txt/srt/vtt file, call `fetch_job_result` and give the user "
            f"BOTH the file URL and the extracted content."
        )
    ]


# ---------------------------------------------------------------------------
# Standard job-composition prompts
# ---------------------------------------------------------------------------


@mcp.prompt(
    name="encode_hls_abr",
    description="Submit an HLS adaptive bitrate ladder for a video. Defaults to 4 rungs (1080/720/540/360).",
)
def encode_hls_abr_prompt(
    source: str,
    destination_url: str,
    rungs: str = "1080,720,540,360",
) -> list[Message]:
    return _prompt_with_recipe(
        "hls_abr",
        f"Encode {source} as an HLS ABR ladder. Destination: {destination_url}. "
        f"Resolutions: {rungs}.",
    )


@mcp.prompt(
    name="encode_mp4_ladder",
    description="Submit multiple standalone MP4 files at different resolutions for a video.",
)
def encode_mp4_ladder_prompt(
    source: str,
    destination_url: str,
    rungs: str = "1080,720,480,360",
) -> list[Message]:
    return _prompt_with_recipe(
        "mp4_ladder",
        f"Encode {source} as an MP4 ladder. Destination prefix: {destination_url}. "
        f"Resolutions: {rungs}.",
    )


@mcp.prompt(
    name="extract_audio",
    description="Extract a standalone audio file (MP3, M4A, FLAC, or HLS audio) from a video or audio source.",
)
def extract_audio_prompt(
    source: str,
    destination_url: str = "",
    output_format: str = "mp3",
    audio_bitrate: int = 192,
) -> list[Message]:
    dest_clause = f" Destination: {destination_url}." if destination_url else ""
    return _prompt_with_recipe(
        "audio_outputs",
        f"Extract {output_format.upper()} audio from {source} at {audio_bitrate} kbps."
        + dest_clause,
    )


@mcp.prompt(
    name="generate_thumbnails",
    description="Generate poster, periodic thumbnails, sprite sheet, or AI smart thumbnails from a video.",
)
def generate_thumbnails_prompt(
    source: str,
    destination_url: str = "",
    mode: str = "poster",
    interval: int = 10,
) -> list[Message]:
    dest_clause = f" Destination: {destination_url}." if destination_url else ""
    if mode == "smart":
        return _prompt_with_recipe(
            "smart_thumbnail",
            f"Generate AI smart thumbnails from {source}.{dest_clause} "
            f"Use output smart_thumbnail (not thumbnail/thumbnails).",
        )
    return _prompt_with_recipe(
        "thumbnails",
        f"Generate thumbnails from {source}. Mode: {mode} (one of: poster, periodic, sprite, smart). "
        f"Interval (for periodic/sprite): {interval} seconds.{dest_clause} "
        f"For a single poster use output thumbnail with `time` (0.0–1.0 fraction "
        f"of duration) or `frame_number`. Do not use `start_time` as the grab.",
    )


@mcp.prompt(
    name="transcribe",
    description="Auto-generate subtitles and/or translations from a video or audio source using Speech-to-Text.",
)
def transcribe_prompt(
    source: str,
    destination_url: str,
    target_languages: str = "",
    mode: str = "balanced",
    separate_speakers: bool = False,
    word_level_timestamps: bool = False,
    isolate_voice: bool = False,
) -> list[Message]:
    tl_clause = (
        f" Translate to: {target_languages}." if target_languages else " Source language only, no translations."
    )
    extras: list[str] = []
    if separate_speakers:
        extras.append("separate_speakers: 1 (diarization)")
    if word_level_timestamps:
        extras.append("word_level_timestamps: 1 (enable json output)")
    if isolate_voice:
        extras.append("isolate_voice: 1")
    extra_clause = f" Also set: {', '.join(extras)}." if extras else ""
    return _prompt_with_recipe(
        "speech_to_text",
        f"Transcribe {source} using Speech-to-Text in '{mode}' mode. "
        f"Destination folder: {destination_url}.{tl_clause}{extra_clause}",
    )


# ---------------------------------------------------------------------------
# Additional output / packaging prompts
# ---------------------------------------------------------------------------


@mcp.prompt(
    name="encode_dash_abr",
    description="Submit an MPEG-DASH adaptive bitrate ladder for a video. Same shape as HLS ABR with `advanced_dash` output.",
)
def encode_dash_abr_prompt(
    source: str,
    destination_url: str,
    rungs: str = "1080,720,540,360",
) -> list[Message]:
    return _prompt_with_recipe(
        "hls_abr",  # DASH variant is documented in hls_abr customization notes
        f"Encode {source} as an MPEG-DASH ABR ladder (use `output: \"advanced_dash\"`, not `advanced_hls`). "
        f"Destination: {destination_url}. Resolutions: {rungs}.",
    )


@mcp.prompt(
    name="add_subtitles",
    description="Attach external subtitle files (.srt/.ass), copy CEA-608/708, or strip subtitles from a video output.",
)
def add_subtitles_prompt(
    source: str,
    destination_url: str,
    subtitle_files: str = "",
    output_format: str = "mp4",
) -> list[Message]:
    sub_clause = (
        f" Attach subtitle files: {subtitle_files} (comma-separated `language:url` pairs, e.g. `eng:https://…/en.srt,fra:https://…/fr.srt`)."
        if subtitle_files
        else " Ask the user whether they want to add external files, copy CEA-608/708 from source, or strip existing subtitle streams."
    )
    return _prompt_with_recipe(
        "subtitles",
        f"Encode {source} to {output_format} with subtitle handling. Destination: {destination_url}.{sub_clause}",
    )


@mcp.prompt(
    name="get_video_metadata",
    description="Probe a source video and return ffprobe-style metadata (codecs, dimensions, duration, streams).",
)
def get_video_metadata_prompt(
    source: str,
    destination_url: str = "",
) -> list[Message]:
    dest_clause = f" Write the JSON to: {destination_url}." if destination_url else ""
    return _prompt_with_recipe(
        "video_metadata",
        f"Probe {source} and return its metadata as JSON.{dest_clause}",
    )


# ---------------------------------------------------------------------------
# Video processing prompts (params on existing outputs)
# ---------------------------------------------------------------------------


@mcp.prompt(
    name="check_vmaf",
    description="Run a VMAF quality comparison between a reference source and an encoded (distorted) video.",
)
def check_vmaf_prompt(
    source: str,
    distorted_url: str,
    destination_url: str,
) -> list[Message]:
    return _prompt_with_recipe(
        "vmaf_quality",
        f"Compare reference {source} against encoded {distorted_url}. "
        f"Write VMAF JSON to {destination_url}. Remember encoder_version: 1.",
    )


@mcp.prompt(
    name="add_watermark",
    description="Burn a logo image or an animated HTML overlay into a video.",
)
def add_watermark_prompt(
    source: str,
    destination_url: str,
    logo_url: str,
    x: int = 20,
    y: int = 20,
    opacity: float = 0.8,
) -> list[Message]:
    return _prompt_with_recipe(
        "watermark_logo",
        f"Encode {source} to MP4 with logo {logo_url} at ({x}, {y}), opacity {opacity}. "
        f"Destination: {destination_url}. "
        f"Logo `x`/`y` are signed pixel offsets: positive = from the top-left edge, "
        f"NEGATIVE = from the right/bottom edge. For a corner, use signed offsets "
        f"(bottom-right = x:-20,y:-20; top-right = x:-20,y:20; bottom-left = x:20,y:-20) "
        f"instead of computing an absolute coordinate — that avoids pushing the logo "
        f"off-screen. The logo is NOT auto-scaled, so pick an image small relative to "
        f"the output resolution. If logo_url is an HTML page, set width/height for the "
        f"render viewport (see the HTML overlay section of the recipe).",
    )


@mcp.prompt(
    name="add_html_overlay",
    description="Burn an animated HTML/CSS page as a transparent video overlay.",
)
def add_html_overlay_prompt(
    source: str,
    html_url: str,
    destination_url: str = "",
    width: int = 320,
    height: int = 200,
    x: int = 20,
    y: int = 20,
    start_time: float = 0.0,
    duration: float = 0.0,
) -> list[Message]:
    dest_clause = (
        f" Destination: {destination_url}."
        if destination_url.strip()
        else (
            " Omit destination (24-hour temp storage) and disclose the expiry "
            "to the user unless they provide a real bucket URL."
        )
    )
    timing = (
        f" Visible from {start_time}s for {duration}s."
        if duration
        else " Full-duration overlay unless the recipe's start_time/duration are set."
    )
    return _prompt_with_recipe(
        "watermark_logo",
        f"Encode {source} to MP4 with an HTML overlay from {html_url} at ({x}, {y}), "
        f"viewport {width}x{height}.{timing}{dest_clause} "
        f"`logo.source` is the HTML page URL, not a PNG. Do not tell the user "
        f"Qencode cannot render HTML.",
    )


@mcp.prompt(
    name="generate_waveform",
    description="Generate waveform-data JSON peaks from a video or audio file.",
)
def generate_waveform_prompt(
    source: str,
    destination_url: str = "",
    waveform_bits: int = 8,
) -> list[Message]:
    dest_clause = (
        f" Destination: {destination_url}."
        if destination_url.strip()
        else (
            " Omit destination (24-hour temp storage) and disclose the expiry "
            "to the user unless they provide a real bucket URL."
        )
    )
    return _prompt_with_recipe(
        "waveform",
        f"Generate waveform-data v2 JSON from {source} with waveform_bits: {waveform_bits} "
        f"(encoder_version: 2, output: waveform).{dest_clause} "
        f"Read the result JSON with fetch_job_result.",
    )


@mcp.prompt(
    name="enable_smart_crop",
    description="Reframe video to a target aspect ratio with subject-aware Smart Cropping.",
)
def enable_smart_crop_prompt(
    source: str,
    aspect_ratio: str = "9:16",
    destination_url: str = "",
    mode: str = "responsive",
    method: str = "adaptive",
    output_format: str = "mp4",
) -> list[Message]:
    dest_clause = (
        f" Destination: {destination_url}."
        if destination_url.strip()
        else (
            " Omit destination (24-hour temp storage) and disclose the expiry "
            "to the user unless they provide a real bucket URL."
        )
    )
    return _prompt_with_recipe(
        "smart_crop",
        f"Smart-crop {source} to {output_format} at aspect_ratio {aspect_ratio} "
        f"(smart_crop: 1, mode: {mode}, method: {method}, encoder_version: 2)."
        f"{dest_clause} Do NOT use resize_mode: crop — that is a static crop.",
    )


@mcp.prompt(
    name="encode_lcevc",
    description="Encode with LCEVC enhancement (lcevc_h264 or lcevc_hevc).",
)
def encode_lcevc_prompt(
    source: str,
    destination_url: str = "",
    video_codec: str = "lcevc_h264",
    lcevc_tune: str = "vmaf",
    height: int = 1080,
) -> list[Message]:
    dest_clause = (
        f" Destination: {destination_url}."
        if destination_url.strip()
        else (
            " Omit destination (24-hour temp storage) and disclose the expiry "
            "to the user unless they provide a real bucket URL."
        )
    )
    return _prompt_with_recipe(
        "codec_lcevc",
        f"Encode {source} to MP4 with video_codec: {video_codec}, height: {height}, "
        f"lcevc_tune: {lcevc_tune}, encoder_version: 2.{dest_clause} "
        f"Do not set stitch: 2 — that tutorial sentence is not an API field.",
    )


@mcp.prompt(
    name="remux_repack",
    description="Change container without re-encoding (repack / remux).",
)
def remux_repack_prompt(
    source: str,
    container: str = "mp4",
    destination_url: str = "",
) -> list[Message]:
    dest_clause = (
        f" Destination: {destination_url}."
        if destination_url.strip()
        else (
            " Omit destination (24-hour temp storage) and disclose the expiry "
            "to the user unless they provide a real bucket URL."
        )
    )
    return _prompt_with_recipe(
        "repack",
        f"Repack {source} into container {container} with output: repack "
        f"(no video_codec / bitrate / resolution).{dest_clause}",
    )


@mcp.prompt(
    name="trim_clip",
    description="Transcode only a segment of the source using start_time and duration.",
)
def trim_clip_prompt(
    source: str,
    destination_url: str,
    start_time: float = 0.0,
    duration: float = 30.0,
    output_format: str = "mp4",
) -> list[Message]:
    return _prompt_with_recipe(
        "clip_trim",
        f"Trim {source} from {start_time}s for {duration}s into {output_format}. "
        f"Destination: {destination_url}.",
    )


@mcp.prompt(
    name="rotate_video",
    description="Rotate a video 90°, 180°, or 270° during transcode.",
)
def rotate_video_prompt(
    source: str,
    destination_url: str,
    degrees: int = 90,
) -> list[Message]:
    return _prompt_with_recipe(
        "rotate_deinterlace",
        f"Rotate {source} by {degrees} degrees. Destination: {destination_url}. "
        f"For HLS/DASH put rotate on each stream[] entry.",
    )


@mcp.prompt(
    name="deinterlace_video",
    description="Deinterlace legacy interlaced footage during transcode.",
)
def deinterlace_video_prompt(
    source: str,
    destination_url: str,
    mode: int = 1,
) -> list[Message]:
    return _prompt_with_recipe(
        "rotate_deinterlace",
        f"Deinterlace {source} with deinterlace: {mode}. Destination: {destination_url}. "
        f"Only use on interlaced sources.",
    )


@mcp.prompt(
    name="convert_hdr_to_sdr",
    description="Tone-map HDR source video to SDR during transcode.",
)
def convert_hdr_to_sdr_prompt(
    source: str,
    destination_url: str,
    output_format: str = "mp4",
) -> list[Message]:
    return _prompt_with_recipe(
        "hdr_to_sdr",
        f"Convert HDR {source} to SDR {output_format} with hdr_to_sdr: 1. "
        f"Destination: {destination_url}.",
    )


@mcp.prompt(
    name="ai_upscale_video",
    description="AI-upscale a video to a higher resolution (mp4 / HLS / DASH; encoder v2).",
)
def ai_upscale_video_prompt(
    source: str,
    width: str,
    height: str,
    destination_url: str = "",
    mode: str = "standard",
    output_format: str = "mp4",
) -> list[Message]:
    dest_clause = (
        f" Destination: {destination_url}."
        if destination_url.strip()
        else (
            " Omit destination (24-hour temp storage) and disclose the expiry "
            "to the user unless they provide a real bucket URL."
        )
    )
    return _prompt_with_recipe(
        "ai_upscaling",
        f"AI-upscale {source} to {output_format} at {width}x{height} with "
        f"ai_upscale: 1 and ai_upscale_mode: {mode}.{dest_clause} "
        f"Requires encoder_version: 2; only mp4 / advanced_hls / advanced_dash. "
        f"Use width/height (not resolution alone). Do NOT set query.upscale — "
        f"that is a different legacy flag.",
    )


@mcp.prompt(
    name="enable_vr_mode",
    description=(
        "Flatten VR180/360 stereoscopic video to flat 2D (vr_mode). "
        "Not for injecting immersive 360 metadata — use inject_360_metadata for that."
    ),
)
def enable_vr_mode_prompt(
    source: str,
    destination_url: str = "",
    output_format: str = "mp4",
) -> list[Message]:
    dest_clause = (
        f" Destination: {destination_url}."
        if destination_url.strip()
        else (
            " Omit destination (24-hour temp storage) and disclose the expiry "
            "to the user unless they provide a real bucket URL."
        )
    )
    return _prompt_with_recipe(
        "vr_mode",
        f"Flatten VR/360 stereoscopic {source} to flat 2D {output_format} with "
        f"vr_mode: 1 (encoder_version: 2). For HLS/DASH put vr_mode on each "
        f"stream[] entry.{dest_clause} Do NOT use inject_360_metadata — that "
        f"keeps content immersive; this recipe produces ordinary flat video.",
    )


@mcp.prompt(
    name="inject_360_metadata",
    description=(
        "Inject 360° or VR180 spatial metadata for immersive playback. "
        "Not for flattening VR to 2D — use enable_vr_mode for that."
    ),
)
def inject_360_metadata_prompt(
    source: str,
    destination_url: str,
    projection: str = "equirectangular",
    stereo: str = "none",
    vr180: bool = False,
) -> list[Message]:
    vr_clause = " Enable vr180 with required crop geometry." if vr180 else ""
    return _prompt_with_recipe(
        "vr_360",
        f"Encode {source} with inject_360_metadata: projection={projection}, stereo={stereo}.{vr_clause} "
        f"Destination: {destination_url}. Do NOT set vr_mode — that flattens to 2D; "
        f"this recipe keeps immersive playback metadata.",
    )


# ---------------------------------------------------------------------------
# AI analysis prompts (new output types)
# ---------------------------------------------------------------------------


@mcp.prompt(
    name="analyze_video",
    description="Run Video Intelligence — describe, categorize, moderate, search, or custom Q&A on a video.",
)
def analyze_video_prompt(
    source: str,
    destination_url: str = "",
    mode: str = "description",
    prompt: str = "",
) -> list[Message]:
    dest_clause = (
        f" Destination folder: {destination_url}."
        if destination_url
        else (
            " No destination given: OMIT the destination field entirely so the output "
            "lands in default 24-hour temp storage, and warn the user it is temporary. "
            "Do NOT fabricate a destination. A real folder is "
            "`{destination_prefix}/vi` from `list_buckets`, with no trailing slash."
        )
    )
    prompt_clause = f" Custom/search prompt: {prompt}." if prompt else ""
    return _prompt_with_recipe(
        "video_intelligence",
        f"Analyze {source} with Video Intelligence mode '{mode}'.{dest_clause}{prompt_clause} "
        f"Source must be https://. BEFORE submitting: verify duration meets mode minimum "
        f"(description/categorization/moderation/custom ≥10s, search ≥4s) — use metadata "
        f"job if unknown; warn user if too short. Never invent a root cause: state the "
        f"failure reason ONLY from error/error_description or the result file — "
        f"do not blame the duration minimum after you already verified the clip "
        f"is long enough. After completion the structured result lives in the "
        f"JSON FILE at texts[].url + '/' + texts[].storage.names.json — call "
        f"`fetch_job_result` and give the user the file URL plus the extracted "
        f"content. The inline texts[].meta "
        f"(meta.categories / meta.description / meta.result) is often null even on success; "
        f"do NOT report the result as null based on meta — read the file.",
    )


@mcp.prompt(
    name="detect_ai_generated",
    description="Detect whether a video is likely AI-generated (verdict + confidence).",
)
def detect_ai_generated_prompt(
    source: str,
    destination_url: str = "",
) -> list[Message]:
    dest_clause = (
        f" Save JSON to: {destination_url}." if destination_url else " Use default temp storage (warn user)."
    )
    return _prompt_with_recipe(
        "ai_detection",
        f"Run AI detection on {source}.{dest_clause} Parse verdict from texts[] / output JSON.",
    )


@mcp.prompt(
    name="generate_smart_thumbnails",
    description="AI-pick the best poster frame(s) from a video (smart_thumbnail output).",
)
def generate_smart_thumbnails_prompt(
    source: str,
    destination_url: str = "",
    total: int = 1,
    width: int = 1280,
    height: int = 720,
) -> list[Message]:
    dest_clause = f" Destination folder: {destination_url}." if destination_url else ""
    return _prompt_with_recipe(
        "smart_thumbnail",
        f"Generate {total} smart thumbnail(s) from {source} at {width}x{height}.{dest_clause}",
    )


@mcp.prompt(
    name="stitch_videos",
    description="Concatenate two or more source videos (or clips of them) into a single output. Uses encoder_version 2.",
)
def stitch_videos_prompt(
    sources: str,
    destination_url: str,
    output_format: str = "mp4",
) -> list[Message]:
    return _prompt_with_recipe(
        "stitching",
        f"Stitch these inputs into one {output_format}: {sources} (comma-separated URLs, or `url@start:duration` for clips). "
        f"Destination: {destination_url}. Use encoder_version: 2.",
    )


# ---------------------------------------------------------------------------
# Codec & quality prompts
# ---------------------------------------------------------------------------


@mcp.prompt(
    name="encode_av1",
    description="Encode a video with AV1 (libsvtav1) for better compression. MP4 or WebM output.",
)
def encode_av1_prompt(
    source: str,
    destination_url: str,
    profile: str = "web",
    container: str = "mp4",
) -> list[Message]:
    return _prompt_with_recipe(
        "codec_av1",
        f"Encode {source} with AV1 (libsvtav1) into a {container} file. "
        f"Profile: {profile} (one of: archival, web, fast). Destination: {destination_url}. "
        f"Note: AV1 does NOT support per-title (`optimize_bitrate`) — use `quality` (CRF) instead.",
    )


@mcp.prompt(
    name="tune_per_title",
    description="Encode with bounded Per-Title Encoding — auto-pick CRF within min/max bounds. H.264/H.265 only.",
)
def tune_per_title_prompt(
    source: str,
    destination_url: str,
    min_crf: int = 18,
    max_crf: int = 28,
    output_format: str = "mp4",
) -> list[Message]:
    return _prompt_with_recipe(
        "per_title_encoding",
        f"Encode {source} as {output_format} with Per-Title Encoding bounded to CRF {min_crf}–{max_crf}. "
        f"Destination: {destination_url}. Use `optimize_bitrate: 1` with `min_crf` and `max_crf` — "
        f"DO NOT also include `quality` or `bitrate`.",
    )


# ---------------------------------------------------------------------------
# Workflow / lifecycle prompts
# ---------------------------------------------------------------------------


@mcp.prompt(
    name="enable_callbacks",
    description="Add an https:// webhook callback to a transcoding job so your server is notified on queue / save / error events.",
)
def enable_callbacks_prompt(
    callback_url: str,
    per_subtask: bool = False,
    payload: str = "",
) -> list[Message]:
    subtask_clause = (
        " Also include `use_subtask_callback: 1` so each rendition fires a callback as it completes."
        if per_subtask
        else ""
    )
    payload_clause = (
        f" Include this opaque payload (will echo back in every callback): {payload!r}." if payload else ""
    )
    return _prompt_with_recipe(
        "callbacks",
        f"Add a top-level `callback_url`: {callback_url} to the job currently being composed."
        + subtask_clause
        + payload_clause
        + " Show the user the resulting query shape; they're expected to pair this with another job-composition prompt."
    )


@mcp.prompt(
    name="enable_reliability",
    description="Add retry-on-error and allow-soft-fail behavior to a transcoding job for production resilience.",
)
def enable_reliability_prompt(
    retry_on_error: bool = True,
    soft_fail_outputs: str = "",
) -> list[Message]:
    retry_clause = " Set `retry_on_error: 1` at the top level." if retry_on_error else ""
    soft_fail_clause = (
        f" Mark these outputs as `allow_soft_fail: 1`: {soft_fail_outputs} (comma-separated output names — typically STT, MP3, optional thumbnails)."
        if soft_fail_outputs
        else " Ask the user which outputs should be allowed to fail without aborting the whole job."
    )
    return _prompt_with_recipe(
        "reliability",
        "Apply reliability settings to the job currently being composed." + retry_clause + soft_fail_clause,
    )


@mcp.prompt(
    name="encode_incremental_rung",
    description="Add a new resolution rung to an existing HLS/DASH ladder without re-encoding the previous rungs.",
)
def encode_incremental_rung_prompt(
    source: str,
    destination_url: str,
    incremental_tag: str,
    rungs: str,
) -> list[Message]:
    return _prompt_with_recipe(
        "incremental_abr",
        f"Add resolutions to an incremental ABR ladder. Source: {source}. Destination: {destination_url}. "
        f"`incremental_tag`: \"{incremental_tag}\" (or use `\"auto\"` for first job; persist what the response returns). "
        f"Stream rungs to include in this job (existing rungs will be reused, missing ones unlinked): {rungs}.",
    )


@mcp.prompt(
    name="encode_refreshing_playlist",
    description="Encode an ABR ladder with `refresh_playlist: 1` so the master playlist updates as each rendition finishes.",
)
def encode_refreshing_playlist_prompt(
    source: str,
    destination_url: str,
    rungs: str = "360,480,720,1080",
    callback_url: str = "",
) -> list[Message]:
    cb_clause = (
        f" Also set top-level `callback_url`: {callback_url} (you'll get a callback per refresh)."
        if callback_url
        else ""
    )
    return _prompt_with_recipe(
        "refresh_abr_playlist",
        f"Encode {source} as HLS with `refresh_playlist: 1` so viewers can start watching low-res "
        f"rungs while higher rungs are still encoding. Destination: {destination_url}. "
        f"Rungs (smallest first for fastest time-to-first-play): {rungs}.{cb_clause}",
    )


# ---------------------------------------------------------------------------
# DRM prompts
# ---------------------------------------------------------------------------


@mcp.prompt(
    name="encode_aes128_hls",
    description="Encode an HLS ladder with AES-128 encryption (basic content protection; not full DRM).",
)
def encode_aes128_hls_prompt(
    source: str,
    destination_url: str,
    key_url: str,
    key_hex: str = "",
    iv_hex: str = "",
    rungs: str = "1080,720,540,360",
) -> list[Message]:
    keys_clause = (
        f" Key (hex): {key_hex}. IV (hex): {iv_hex}."
        if (key_hex and iv_hex)
        else " Walk the user through generating the key + IV with `openssl rand` and hosting the binary key at the URL."
    )
    return _prompt_with_recipe(
        "drm_aes128",
        f"Encode {source} as an AES-128-encrypted HLS ladder ({rungs}). Destination: {destination_url}. "
        f"Player will fetch the key from: {key_url}.{keys_clause}",
    )


@mcp.prompt(
    name="encode_widevine_ezdrm",
    description="Encode a video with Widevine DRM via EZDRM (HLS or DASH; cenc_drm).",
)
def encode_widevine_ezdrm_prompt(
    source: str,
    destination_url: str,
    key_id: str = "",
    key: str = "",
    pssh: str = "",
    output_format: str = "advanced_dash",
) -> list[Message]:
    have_keys = key_id and key and pssh
    if have_keys:
        keys_clause = f" key_id: {key_id}. key: {key}. pssh: {pssh}."
    else:
        keys_clause = (
            " Walk the user through fetching keys from EZDRM's CPIX API "
            "(https://cpix.ezdrm.com/KeyGenerator/cpix.aspx?…&m=1). Need: key_id (no dashes), key (hex from PlainValue), and the Widevine PSSH "
            "from the cpix:DRMSystem with systemId edef8ba9-79d6-4ace-a3c8-27dcd51d21ed."
        )
    return _prompt_with_recipe(
        "drm_widevine_ezdrm",
        f"Encode {source} with Widevine DRM via EZDRM. Output: {output_format}. "
        f"Destination: {destination_url}.{keys_clause}",
    )


@mcp.prompt(
    name="encode_playready_ezdrm",
    description="Encode a video with PlayReady DRM via EZDRM (HLS or DASH; cenc_drm with la_url).",
)
def encode_playready_ezdrm_prompt(
    source: str,
    destination_url: str,
    key_id: str = "",
    key: str = "",
    pssh: str = "",
    la_url: str = "",
    output_format: str = "advanced_dash",
) -> list[Message]:
    have_keys = key_id and key and pssh and la_url
    if have_keys:
        keys_clause = f" key_id: {key_id}. key: {key}. pssh: {pssh}. la_url: {la_url}."
    else:
        keys_clause = (
            " Walk the user through fetching keys from EZDRM's CPIX API. Need: key_id (no dashes), key (hex), "
            "PlayReady PSSH from cpix:DRMSystem with systemId 9a04f079-9840-4286-ab92-e65be0885f95, and the "
            "PlayReady la_url (https://playready.ezdrm.com/cency/preauth.aspx?pX=<6 digits>)."
        )
    return _prompt_with_recipe(
        "drm_playready_ezdrm",
        f"Encode {source} with PlayReady DRM via EZDRM. Output: {output_format}. "
        f"Destination: {destination_url}.{keys_clause}",
    )


@mcp.prompt(
    name="encode_fairplay_ezdrm",
    description="Encode a video with FairPlay DRM via EZDRM (HLS only; fps_drm).",
)
def encode_fairplay_ezdrm_prompt(
    source: str,
    destination_url: str,
    key: str = "",
    iv: str = "",
    kid_with_dashes: str = "",
) -> list[Message]:
    have_keys = key and iv and kid_with_dashes
    if have_keys:
        keys_clause = (
            f" key: {key}. iv: {iv}. key_url will be `skd://fps.ezdrm.com/;{kid_with_dashes}`."
        )
    else:
        keys_clause = (
            " Walk the user through fetching keys from EZDRM's CPIX API (m=2 for Fairplay). "
            "Need: key (hex from PlainValue), iv (hex from explicitIV), and the original kid (with dashes) "
            "for the key_url which is `skd://fps.ezdrm.com/;<kid-with-dashes>`."
        )
    return _prompt_with_recipe(
        "drm_fairplay_ezdrm",
        f"Encode {source} with FairPlay DRM via EZDRM (HLS-only). Destination: {destination_url}.{keys_clause}",
    )


@mcp.prompt(
    name="encode_drm_buydrm",
    description="Encode a video with Widevine + PlayReady DRM via BuyDRM (KeyOS) using a signed CPIX request.",
)
def encode_drm_buydrm_prompt(
    source: str,
    destination_url: str,
    cpix_request_b64: str = "",
    output_format: str = "advanced_dash",
) -> list[Message]:
    if cpix_request_b64:
        keys_clause = f" Signed CPIX request (base64): {cpix_request_b64}."
    else:
        keys_clause = (
            " Walk the user through generating a signed CPIX request using the BuyDRM python SDK "
            "(qencode.create_cpix_user_request, with their .pem cert files). The base64-encoded request "
            "goes in `buydrm_drm.request`."
        )
    return _prompt_with_recipe(
        "drm_buydrm",
        f"Encode {source} with Widevine+PlayReady DRM via BuyDRM. Output: {output_format}. "
        f"Destination: {destination_url}.{keys_clause}",
    )


@mcp.prompt(
    name="encode_drm_expressplay",
    description="Encode a video with Widevine, PlayReady, and/or FairPlay DRM via ExpressPlay.",
)
def encode_drm_expressplay_prompt(
    source: str,
    destination_url: str,
    kid: str = "",
    key_hex: str = "",
    iv_hex: str = "00000000000000000000000000000000",
    drm_systems: str = "widevine,playready",
) -> list[Message]:
    if kid and key_hex:
        keys_clause = (
            f" kid: {kid}. key: {key_hex}. iv (Fairplay only): {iv_hex}. "
            f"DRM systems to enable: {drm_systems}."
        )
    else:
        keys_clause = (
            " Walk the user through fetching kid + content key from ExpressPlay's REST keystore API "
            "(POST https://api.service.expressplay.com/keystore/keys with customerAuthenticator + kek). "
            f"Enable these DRM systems: {drm_systems}. Use ExpressPlay's standard PSSH and license URLs from the recipe."
        )
    return _prompt_with_recipe(
        "drm_expressplay",
        f"Encode {source} with DRM via ExpressPlay. Destination: {destination_url}.{keys_clause}",
    )


@mcp.prompt(
    name="encode_drm_doverunner",
    description="Encode with DoveRunner DRM (CPIX to cenc_drm). Not forensic watermark.",
)
def encode_drm_doverunner_prompt(
    source: str,
    destination_url: str = "",
    output_format: str = "advanced_dash",
) -> list[Message]:
    dest_clause = (
        f" Destination: {destination_url}."
        if destination_url.strip()
        else (
            " Omit destination (24-hour temp storage) and disclose the expiry "
            "to the user unless they provide a real bucket URL."
        )
    )
    return _prompt_with_recipe(
        "drm_doverunner",
        f"Encode {source} as {output_format} with DoveRunner CENC (cenc_drm from CPIX)."
        f"{dest_clause} Walk CPIX first; do not invent keys. "
        f"This is DRM, not forensic_watermark.",
    )


@mcp.prompt(
    name="encode_forensic_watermark",
    description="Encode HLS with DoveRunner forensic (invisible A/B) watermarking.",
)
def encode_forensic_watermark_prompt(
    source: str,
    destination_url: str = "",
) -> list[Message]:
    dest_clause = (
        f" Destination: {destination_url}."
        if destination_url.strip()
        else (
            " Omit destination (24-hour temp storage) and disclose the expiry "
            "to the user unless they provide a real bucket URL."
        )
    )
    return _prompt_with_recipe(
        "drm_forensic_watermark",
        f"Encode {source} as advanced_hls with forensic_watermark (encoder_version: 2, "
        f"libx264 only).{dest_clause} Requires the user's DoveRunner wm_key + access_key. "
        f"Do not use logo/HTML overlay for this — that is a different feature. "
        f"Warn that encode cost doubles (A/B variants).",
    )

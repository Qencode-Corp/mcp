"""Project a Qencode ``/v1/status`` payload into the jobs-list widget rows.

The transcoding API has no account-wide job history: a row exists only for a
``task_token`` the caller already has. This module is the pure mapping from
that status object into the compact card shape the widget renders — no I/O.
"""

from __future__ import annotations

import re
from posixpath import splitext
from typing import Any
from urllib.parse import urlsplit

# Widget badge keys. Upstream uses ``processing`` in some fakes / nodes and
# ``failed`` as a terminal alias of ``error``.
_STATUS_ALIASES: dict[str, str] = {
    "completed": "completed",
    "error": "error",
    "failed": "error",
    "downloading": "downloading",
    "queued": "queued",
    "encoding": "encoding",
    "processing": "encoding",
    "saving": "saving",
}

# Public ``/v1/status`` is a coarse running-vs-done view. In-flight rows
# still follow the per-job master (portal does too) — compact often stays
# on ``queued`` / 0% after the master has moved to encoding.
_IN_FLIGHT_BADGES = frozenset({"downloading", "queued", "encoding", "saving"})

_EXT_LABELS: dict[str, str] = {
    ".m3u8": "HLS playlist",
    ".mpd": "DASH",
    ".mp4": "MP4 (H.264)",
    ".webm": "WebM",
    ".mp3": "MP3",
    ".m4a": "M4A",
    ".flac": "FLAC",
    ".gif": "GIF",
    ".json": "JSON",
    ".vtt": "Subtitles (VTT)",
    ".srt": "Subtitles (SRT)",
    ".txt": "Transcript",
    ".jpg": "Thumbnail",
    ".jpeg": "Thumbnail",
    ".png": "Thumbnail",
    ".webp": "Thumbnail",
}

_OUTPUT_TYPE_LABELS: dict[str, str] = {
    "mp4": "MP4 (H.264)",
    "webm": "WebM",
    "advanced_hls": "HLS playlist",
    "advanced_dash": "DASH",
    "webm_dash": "WebM DASH",
    "repack": "Repack",
    "mp3": "MP3",
    "m4a": "M4A",
    "hls_audio": "HLS audio",
    "flac": "FLAC",
    "gif": "GIF",
    "thumbnail": "Thumbnail",
    "thumbnails": "Thumbnails",
    "smart_thumbnail": "Smart thumbnail",
    "metadata": "Metadata",
    "speech_to_text": "Speech-to-Text",
    "vmaf": "VMAF",
    "video_intelligence": "Video Intelligence",
    "ai_detection": "AI Detection",
}

_KIND_LABELS: dict[str, str] = {
    "video": "Video",
    "audio": "Audio",
    "image": "Image",
    "text": "Text",
}

_KIND_FROM_OUTPUT: dict[str, str] = {
    "mp4": "video",
    "webm": "video",
    "advanced_hls": "video",
    "advanced_dash": "video",
    "webm_dash": "video",
    "repack": "video",
    "gif": "video",
    "mp3": "audio",
    "m4a": "audio",
    "hls_audio": "audio",
    "flac": "audio",
    "thumbnail": "image",
    "thumbnails": "image",
    "smart_thumbnail": "image",
    "metadata": "text",
    "speech_to_text": "text",
    "vmaf": "text",
    "video_intelligence": "text",
    "ai_detection": "text",
}

_KIND_FROM_EXT: dict[str, str] = {
    ".m3u8": "video",
    ".mpd": "video",
    ".mp4": "video",
    ".webm": "video",
    ".gif": "video",
    ".mp3": "audio",
    ".m4a": "audio",
    ".flac": "audio",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".webp": "image",
    ".json": "text",
    ".vtt": "text",
    ".srt": "text",
    ".txt": "text",
}


def portal_origin_for_resource(resource_url: str) -> str:
    """Portal origin for this RS host: ``mcp-qa.qencode.com`` → ``portal-qa``.

    Job pages live at ``{origin}/my_encodings/{task_token}``. Unknown or
    local hosts fall back to production portal.
    """
    host = (urlsplit(resource_url).hostname or "").lower()
    if host == "mcp.qencode.com":
        return "https://portal.qencode.com"
    if host.startswith("mcp-") and host.endswith(".qencode.com"):
        return f"https://portal-{host[4:]}"
    return "https://portal.qencode.com"


def _portal_job_url(task_token: str, origin: str) -> str:
    base = origin.strip().rstrip("/")
    token = task_token.strip()
    if not base or not token or not base.startswith("https://"):
        return ""
    return f"{base}/my_encodings/{token}"


def normalize_job_status(raw: Any) -> str:
    """Map an upstream status string onto a widget badge key."""
    key = str(raw or "").strip().lower()
    return _STATUS_ALIASES.get(key, key or "queued")


def format_duration(value: Any) -> str:
    """Render a duration in seconds as ``HH:MM:SS``. Empty when unknown."""
    seconds = _as_float(value)
    if seconds is None or seconds < 0:
        return ""
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_size_mb(value: Any) -> str:
    """Render a size in megabytes (Qencode ``videos[].size`` / ``source_size``)."""
    mb = _as_float(value)
    if mb is None or mb < 0:
        return ""
    if mb >= 100:
        return f"{mb:.1f} MB"
    if mb >= 1:
        return f"{mb:.1f} MB"
    kb = mb * 1024
    if kb >= 1:
        return f"{kb:.1f} KB"
    return f"{mb:.2f} MB"


def _is_unknown_token_stub(status: dict[str, Any] | None) -> bool:
    """True when ``/v1/status`` did not find a job.

    QA returns a dict (not a missing key) for a made-up token: ``status_url``
    plus empty ``videos[]`` / ``texts[]``, and no ``status`` / ``error``.
    Treating that as a real job made the card show **Queued**.
    """
    if not isinstance(status, dict):
        return True
    raw = status.get("status")
    if isinstance(raw, str) and raw.strip():
        return False
    if _is_job_error_flag(status.get("error")):
        return False
    return not _has_https_output(status)


def needs_master_detail(status: dict[str, Any] | None) -> bool:
    """True when compact ``/v1/status`` is not the authoritative card row.

    Follow the per-job master ``status_url`` (same hop as
    ``get_job_status_detailed``) when:

    - the job is in flight — the public endpoint often stays on
      ``queued`` / 0% while the master (and the portal) already show
      encoding;
    - the job is a completed stub with no https output URLs.

    Failed jobs (``error: 1``) are not hydrated — leftover
    ``duration`` / ``videos[].size`` after a save/download fail is not
    trustworthy card data. Missing ``status_url`` cannot be followed.
    An unknown-token stub is not in-flight — do not follow its
    generic ``status_url``.
    """
    if not isinstance(status, dict) or _is_unknown_token_stub(status):
        return False
    if _is_job_error_flag(status.get("error")):
        return False
    status_url = status.get("status_url")
    if not isinstance(status_url, str) or not status_url.strip():
        return False
    badge = normalize_job_status(status.get("status"))
    if badge in _IN_FLIGHT_BADGES:
        return True
    if badge != "completed":
        return False
    return not _has_https_output(status)


def card_from_status(
    task_token: str,
    status: dict[str, Any] | None,
    *,
    portal_origin: str = "",
) -> dict[str, Any]:
    """Build one widget row from a ``/v1/status`` object (or a missing job)."""
    missing = _is_unknown_token_stub(status)
    payload = {} if missing else status
    badge = "error" if missing else normalize_job_status(payload.get("status"))
    # Job-level ``error`` is a 0/1 flag, independent of the ``status`` string.
    # Compact ``/v1/status`` (and some master payloads) report a download
    # failure as ``status: "completed"`` + ``error: 1`` — treating that as
    # Completed hid portal Errors. ``error: 1`` always wins.
    if not missing and _is_job_error_flag(payload.get("error")):
        badge = "error"
    error_text = ""
    if missing:
        error_text = "Unknown job — this task token was not found."
    elif badge == "error":
        desc = payload.get("error_description")
        if isinstance(desc, str):
            error_text = desc.strip()
    portal = _portal_job_url(task_token, portal_origin)
    if badge == "error":
        # Size / duration / output URLs on a failed job can be leftover
        # source stats or an encode that never landed in storage.
        return {
            "id": task_token,
            "project": "",
            "len": "",
            "size": "",
            "fmt": "",
            "kind": "",
            "expire": "",
            "portal_url": portal,
            "status": "error",
            "percent": None,
            "error": error_text,
            "warning": "",
            "outputs": [],
        }
    outputs = _collect_outputs(payload)
    kind, fmt = _kind_and_fmt(payload, outputs)
    # Output size (portal "Size" tile), not top-level ``source_size``.
    size = _sum_output_size(payload)
    duration = format_duration(payload.get("duration"))
    if not duration:
        for item in payload.get("videos") or []:
            if isinstance(item, dict) and item.get("duration") is not None:
                duration = format_duration(item.get("duration"))
                if duration:
                    break
    return {
        "id": task_token,
        "project": "",
        "len": duration,
        "size": size,
        "fmt": fmt,
        "kind": kind,
        "expire": _temp_expire(payload),
        "portal_url": portal,
        "status": badge or "queued",
        "percent": _as_float(payload.get("percent")),
        "error": error_text,
        "warning": _first_warning(payload),
        "outputs": outputs,
    }


def cards_from_statuses(
    task_tokens: list[str],
    statuses: dict[str, Any],
    *,
    portal_origin: str = "",
) -> list[dict[str, Any]]:
    """Project each requested token, preserving caller order."""
    rows: list[dict[str, Any]] = []
    for token in task_tokens:
        raw = statuses.get(token)
        rows.append(
            card_from_status(
                token,
                raw if isinstance(raw, dict) else None,
                portal_origin=portal_origin,
            )
        )
    return rows


def _is_job_error_flag(value: Any) -> bool:
    """True when ``/v1/status`` ``error`` means the job failed (0/1 flag)."""
    if value in (None, False, 0, "0"):
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return bool(value)


def _as_float(value: Any) -> float | None:
    if value is None or value is False:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _https_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    if url.startswith("https://"):
        return url
    return None


# ``texts[].url`` for analysis / STT is a folder prefix. The files live at
# ``url + "/" + storage.names.<type>``. Only a single path segment with a
# known text extension is accepted — never ``..`` / slashes / host tricks.
_SAFE_RESULT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_RESULT_FILE_NAME_EXTS = frozenset(
    {".json", ".txt", ".srt", ".vtt", ".webvtt", ".csv", ".xml", ".log"}
)


def _safe_result_filename(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not name or ".." in name or "/" in name or "\\" in name:
        return None
    if not _SAFE_RESULT_NAME.fullmatch(name):
        return None
    if splitext(name)[1].lower() not in _RESULT_FILE_NAME_EXTS:
        return None
    return name


def _names_from_storage(entry: dict[str, Any]) -> list[str]:
    storage = entry.get("storage")
    if not isinstance(storage, dict):
        return []
    names = storage.get("names")
    raw: list[Any]
    if isinstance(names, dict):
        raw = list(names.values())
    elif isinstance(names, list):
        raw = names
    else:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for item in raw:
        name = _safe_result_filename(item)
        if name and name not in seen:
            seen.add(name)
            found.append(name)
    return found


def _entry_file_urls(entry: dict[str, Any], array_key: str) -> list[str]:
    """https file URLs for one status entry; empty if only a dead folder."""
    base = _https_url(entry.get("url") or entry.get("download_url"))
    if not base:
        return []
    if _path_ext(base):
        return [base.rstrip("/")]
    names = _names_from_storage(entry)
    if names:
        root = base.rstrip("/")
        return [f"{root}/{name}" for name in names]
    # Analysis ``texts[]`` folders 403 if opened as-is. Media folders stay
    # as before (HLS / thumbnails may still only expose a prefix).
    if array_key == "texts":
        return []
    return [base]


def _path_ext(url: str) -> str:
    path = (urlsplit(url).path or "").lower()
    for ext in _KIND_FROM_EXT:
        if path.endswith(ext):
            return ext
    return ""


def _classify_entry(entry: dict[str, Any], array_key: str) -> tuple[str, str]:
    """Return ``(kind, detail)`` for one ``videos[]`` / ``audios[]`` / … item."""
    type_key = str(entry.get("output") or entry.get("output_format") or "").strip().lower()
    kind = _KIND_FROM_OUTPUT.get(type_key, "")
    detail = _OUTPUT_TYPE_LABELS.get(type_key, "")
    url = str(entry.get("url") or entry.get("download_url") or "")
    ext = _path_ext(url) if url else ""
    if not kind and ext:
        kind = _KIND_FROM_EXT.get(ext, "")
    if not detail and ext:
        detail = _EXT_LABELS.get(ext, "")
    if not kind:
        kind = {"videos": "video", "audios": "audio", "images": "image", "texts": "text"}.get(
            array_key, ""
        )
        # Probe/analysis JSON often lands in ``videos[]`` with ``output_format``.
        if kind == "video" and ext in {".json", ".txt", ".srt", ".vtt"}:
            kind = "text"
    if not detail:
        detail = _KIND_LABELS.get(kind, "")
    return kind, detail


def _kind_and_fmt(status: dict[str, Any], outputs: list[dict[str, str]]) -> tuple[str, str]:
    kinds: list[str] = []
    details: list[str] = []
    for key in ("videos", "audios", "images", "texts"):
        entries = status.get(key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            kind, detail = _classify_entry(entry, key)
            if kind:
                kinds.append(kind)
            if detail:
                details.append(detail)
    if not kinds and not details:
        labels = [item["format"] for item in outputs if item.get("format")]
        return "", _summarize_formats(labels)
    unique_kinds = list(dict.fromkeys(kinds))
    unique_details = list(dict.fromkeys(details))
    if len(unique_kinds) == 1:
        kind_label = _KIND_LABELS[unique_kinds[0]]
    elif unique_kinds:
        kind_label = "Mixed"
    else:
        kind_label = ""
    return kind_label, _summarize_formats(unique_details)


def _label_from_url(url: str) -> str:
    ext = _path_ext(url)
    return _EXT_LABELS.get(ext, "")


def _label_from_output_type(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return _OUTPUT_TYPE_LABELS.get(value.strip().lower(), "")


def _output_entries(status: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for key in ("videos", "audios", "images", "texts"):
        entries = status.get(key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict):
                found.append(entry)
    return found


def _has_https_output(status: dict[str, Any]) -> bool:
    for entry in _output_entries(status):
        if _https_url(entry.get("url") or entry.get("download_url")):
            return True
    return False


def _is_video_intelligence_search(entry: dict[str, Any]) -> bool:
    """True for VI ``search`` — API ``size`` is the source video, not the JSON."""
    meta = entry.get("meta")
    if isinstance(meta, dict) and str(meta.get("mode") or "").strip().lower() == "search":
        return True
    type_key = str(entry.get("output") or entry.get("output_format") or "").strip().lower()
    if type_key != "video_intelligence":
        return False
    storage = entry.get("storage")
    if isinstance(storage, dict):
        names = storage.get("names")
        if isinstance(names, dict) and str(names.get("json") or "").lower() == "search.json":
            return True
        if str(storage.get("playlist") or "").lower() == "search.json":
            return True
    url = str(entry.get("url") or entry.get("download_url") or "")
    return url.rstrip("/").lower().endswith("search.json")


def _entry_size_mb(entry: dict[str, Any]) -> float | None:
    if _is_video_intelligence_search(entry):
        return None
    mb = _as_float(entry.get("size"))
    if mb is None or mb <= 0:
        return None
    return mb


def _sum_output_size(status: dict[str, Any]) -> str:
    """Sum ``size`` (MB) across video/audio/image/text outputs; skip zeros."""
    total = 0.0
    found = False
    for entry in _output_entries(status):
        mb = _entry_size_mb(entry)
        if mb is None:
            continue
        total += mb
        found = True
    return format_size_mb(total) if found else ""


def _is_temp_storage(storage: dict[str, Any]) -> bool:
    """True for Qencode 24h temp storage, not a user destination / Media Storage."""
    kind = str(storage.get("type") or "").strip().lower()
    if kind == "local":
        return True
    zip_info = storage.get("zip")
    if isinstance(zip_info, dict):
        bucket = str(zip_info.get("bucket") or "").lower()
        if "qencode-temp" in bucket:
            return True
    return False


def _temp_expire(status: dict[str, Any]) -> str:
    """Earliest ``storage.expire`` among temp outputs; empty for durable files."""
    expires: list[str] = []
    for entry in _output_entries(status):
        storage = entry.get("storage")
        if not isinstance(storage, dict) or not _is_temp_storage(storage):
            continue
        raw = storage.get("expire")
        if isinstance(raw, str) and raw.strip():
            expires.append(raw.strip())
    return min(expires) if expires else ""


def _collect_outputs(status: dict[str, Any]) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for key in ("videos", "audios", "images", "texts"):
        entries = status.get(key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            urls = _entry_file_urls(entry, key)
            mb = _entry_size_mb(entry)
            size = format_size_mb(mb) if mb is not None else ""
            type_label = _label_from_output_type(
                entry.get("output") or entry.get("output_format")
            )
            for i, url in enumerate(urls):
                if url in seen:
                    continue
                label = type_label or _label_from_url(url) or key.rstrip("s").title()
                seen.add(url)
                found.append(
                    {
                        "format": label,
                        "url": url,
                        # Status ``size`` is per entry, not per named file.
                        "size": size if i == 0 else "",
                    }
                )
    return found


def _summarize_formats(labels: list[str]) -> str:
    unique = list(dict.fromkeys(label for label in labels if label))
    if not unique:
        return ""
    if len(unique) <= 3:
        return " + ".join(unique)
    return "Multiple"


def _first_warning(status: dict[str, Any]) -> str:
    warnings = status.get("warnings")
    if not isinstance(warnings, list):
        return ""
    for entry in warnings:
        if isinstance(entry, dict):
            for key in ("message", "details"):
                value = entry.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        elif isinstance(entry, str) and entry.strip():
            return entry.strip()
    return ""


# Agent follow-up for a completed card row. Extensions first; format labels
# only when the URL has no recognised suffix (some analysis files land as
# ``…/categorization.json`` already, but a missing ext still happens).
_PLAYABLE_EXTS = frozenset({".mp4", ".webm", ".m3u8", ".mpd"})
_RESULT_FILE_EXTS = frozenset({".json", ".txt", ".srt", ".vtt"})
_PLAYABLE_FORMATS = frozenset(
    {
        _EXT_LABELS[".mp4"],
        _EXT_LABELS[".webm"],
        _EXT_LABELS[".m3u8"],
        _EXT_LABELS[".mpd"],
        _OUTPUT_TYPE_LABELS["mp4"],
        _OUTPUT_TYPE_LABELS["webm"],
        _OUTPUT_TYPE_LABELS["advanced_hls"],
        _OUTPUT_TYPE_LABELS["advanced_dash"],
        _OUTPUT_TYPE_LABELS["webm_dash"],
    }
)
_RESULT_FILE_FORMATS = frozenset(
    {
        _EXT_LABELS[".json"],
        _EXT_LABELS[".txt"],
        _EXT_LABELS[".srt"],
        _EXT_LABELS[".vtt"],
        _OUTPUT_TYPE_LABELS["metadata"],
        _OUTPUT_TYPE_LABELS["speech_to_text"],
        _OUTPUT_TYPE_LABELS["vmaf"],
        _OUTPUT_TYPE_LABELS["video_intelligence"],
        _OUTPUT_TYPE_LABELS["ai_detection"],
    }
)


def _classify_card_output(item: dict[str, Any]) -> str:
    """``player``, ``result``, or empty — never both for one URL."""
    url = item.get("url")
    if not isinstance(url, str) or not url.startswith("https://"):
        return ""
    ext = _path_ext(url)
    if ext in _PLAYABLE_EXTS:
        return "player"
    if ext in _RESULT_FILE_EXTS:
        return "result"
    fmt = item.get("format") or ""
    if fmt in _PLAYABLE_FORMATS:
        return "player"
    if fmt in _RESULT_FILE_FORMATS:
        return "result"
    return ""


def next_from_jobs(jobs: list[dict[str, Any]]) -> str | None:
    """Trusted next-step copy for the agent, or ``None``.

    Set only when a row is ``completed`` and has a playable video URL
    (mp4 / webm / HLS / DASH) or a json/txt/srt/vtt result file.
    Interpolates https URLs already on the card — not a WRAP_FIELDS key
    (wrapping would hide the instruction). In-flight, error, thumbnail,
    and audio-only rows produce no hint.
    """
    lines: list[str] = []
    for job in jobs:
        if job.get("status") != "completed":
            continue
        token = str(job.get("id") or "").strip()
        outputs = job.get("outputs")
        if not token or not isinstance(outputs, list):
            continue
        playable: str | None = None
        result_urls: list[str] = []
        for item in outputs:
            if not isinstance(item, dict):
                continue
            kind = _classify_card_output(item)
            url = item.get("url")
            if not isinstance(url, str):
                continue
            if kind == "player" and playable is None:
                playable = url
            elif kind == "result":
                result_urls.append(url)
        bits: list[str] = []
        if playable:
            bits.append(
                f"a player is available — call `open_player` on {playable} "
                "and tell the user the player is in the tool result above "
                "(do not only paste the link)"
            )
        if result_urls:
            listed = ", ".join(result_urls)
            target = f"each of these URLs ({listed})" if len(result_urls) > 1 else listed
            bits.append(
                f"call `fetch_job_result` on {target} and give the "
                "user the file URL plus a summary of `result_json` / "
                "`result_content` (do not only paste the link)"
            )
        if bits:
            lines.append(f"Job {token}: " + "; ".join(bits) + ".")
    if not lines:
        return None
    return "\n".join(lines)

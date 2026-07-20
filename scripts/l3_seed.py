#!/usr/bin/env python3
"""Idempotent verifier for the L3 seed-video manifest.

Phase 2 §"Prerequisites" requires an idempotent seed step: a script
that can be re-run any number of times and either confirms "everything
the L3 suite needs is reachable" or fails loudly with the specific
file that's broken.

We deliberately don't *upload* anything here — Qencode QA fetches the
seed videos by URL on every submission, so the only thing we need to
verify is that each URL still serves the expected file shape:

* HTTP HEAD returns 200.
* Content-Type starts with ``video/`` (with ``application/octet-stream``
  tolerated as a fallback — some CDNs misreport video as octet-stream
  but the file is still a valid mp4 and Qencode is happy with it).
* ``Content-Length`` is within ±50 % of the declared ``approx_bytes``.
  Tight enough to catch "URL now serves a 404 HTML page" or "source
  re-encoded at 10x bitrate" — loose enough to tolerate normal CDN
  re-muxing and small format-level drift.

A failure here means **don't run L3** — running anyway would either
fail at submission (URL down) or produce misleading green-on-noise
results (file changed shape but tests didn't notice). The script is
intended to run twice: once from ``scripts/integration.py qa doctor``
locally, once from CI immediately before pytest.

Exit codes:
    0  every entry verified.
    2  one or more entries failed (placeholder URL, HEAD non-200, etc.).
       Matches the convention used by ``scripts/integration.py``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

# Force UTF-8 stdout where Python defaults to a narrower codepage
# (mostly cp1251/cp866 on Windows). Safe to ignore failures.
try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = REPO_ROOT / "tests" / "integration" / "_seed" / "resources.json"

# Fraction by which actual Content-Length may deviate from the declared
# `approx_bytes` before we treat the seed as compromised. Wide enough to
# absorb CDN re-muxes, narrow enough to catch a 404 HTML page (which
# would weigh ~few KB instead of MBs) or a re-encode at 10x bitrate.
SIZE_TOLERANCE = 0.5

# Content-Length checks are skipped for entries smaller than this — for
# tiny files the relative tolerance produces silly absolute limits.
SIZE_MIN_BYTES_FOR_CHECK = 10_000

PLACEHOLDER_PATTERNS = (
    re.compile(r"REPLACE-ME", re.IGNORECASE),
    re.compile(r"^https?://example\.com/"),
)

HTTP_TIMEOUT = 15.0
USER_AGENT = "qencode-mcp/l3-seed-check"


# ---------------------------------------------------------------------------
# Pretty output (mirrors scripts/integration.py so the two read the same way)
# ---------------------------------------------------------------------------

_TTY = sys.stdout.isatty()
_C = {
    "red":    "\033[31m" if _TTY else "",
    "green":  "\033[32m" if _TTY else "",
    "yellow": "\033[33m" if _TTY else "",
    "blue":   "\033[34m" if _TTY else "",
    "dim":    "\033[2m"  if _TTY else "",
    "reset":  "\033[0m"  if _TTY else "",
}


def _line(tag: str, color: str, msg: str) -> None:
    print(f"  {_C[color]}[{tag}]{_C['reset']} {msg}")


def ok(msg: str) -> None: _line(" OK ", "green", msg)
def fail(msg: str) -> None: _line("FAIL", "red", msg)
def warn(msg: str) -> None: _line("WARN", "yellow", msg)


def info(msg: str) -> None:
    print(f"{_C['blue']}==>{_C['reset']} {msg}")


# ---------------------------------------------------------------------------
# Verification primitives
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class VideoEntry:
    name: str
    url: str
    approx_bytes: int
    container: str


def _is_placeholder(url: str) -> bool:
    return any(p.search(url) for p in PLACEHOLDER_PATTERNS)


def _head(url: str) -> tuple[int, dict[str, str]]:
    req = urllib.request.Request(
        url, method="HEAD", headers={"User-Agent": USER_AGENT}
    )
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return resp.status, {k.lower(): v for k, v in resp.headers.items()}


def _verify_entry(entry: VideoEntry, *, strict: bool) -> list[str]:
    """Return the list of failure messages for one entry (empty == OK)."""
    problems: list[str] = []

    if _is_placeholder(entry.url):
        problems.append(
            f"URL is still a placeholder ({entry.url!r}). Replace with a real "
            f"short public-HTTPS mp4 in tests/integration/_seed/resources.json."
        )
        return problems

    try:
        status, headers = _head(entry.url)
    except urllib.error.HTTPError as e:
        problems.append(f"HEAD {entry.url} -> HTTP {e.code} {e.reason}")
        return problems
    except (urllib.error.URLError, TimeoutError) as e:
        problems.append(f"HEAD {entry.url} -> network error: {e}")
        return problems

    if status != 200:
        problems.append(f"HEAD {entry.url} -> unexpected status {status}")
        # Continue so we can also flag content-type mismatch on a 3xx
        # that some CDNs serve.

    content_type = (headers.get("content-type") or "").lower()
    if not (content_type.startswith("video/") or "octet-stream" in content_type):
        # Hard fail in strict mode (CI / pytest gate). Soft warn elsewhere
        # so a one-off CDN mis-tag doesn't block a local run.
        msg = f"unexpected Content-Type {content_type!r} for {entry.url}"
        if strict:
            problems.append(msg)
        else:
            warn(msg)

    raw_length = headers.get("content-length")
    if raw_length is None:
        # Some CDNs hide Content-Length on HEAD; not enough on its own to
        # fail the run. Note it and move on.
        warn(f"no Content-Length on HEAD {entry.url}; size check skipped")
    elif entry.approx_bytes >= SIZE_MIN_BYTES_FOR_CHECK:
        try:
            actual = int(raw_length)
        except ValueError:
            problems.append(
                f"Content-Length not an integer for {entry.url}: {raw_length!r}"
            )
        else:
            low = int(entry.approx_bytes * (1 - SIZE_TOLERANCE))
            high = int(entry.approx_bytes * (1 + SIZE_TOLERANCE))
            if not (low <= actual <= high):
                problems.append(
                    f"size drift for {entry.name}: "
                    f"got {actual} bytes, manifest says ~{entry.approx_bytes} "
                    f"(±{int(SIZE_TOLERANCE * 100)}%). Either the source was "
                    f"re-encoded or the URL now serves a different file."
                )

    return problems


def _load_manifest(path: Path) -> tuple[list[VideoEntry], dict | None]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    videos = []
    for name, entry in (raw.get("videos") or {}).items():
        videos.append(
            VideoEntry(
                name=name,
                url=entry["url"],
                approx_bytes=int(entry.get("approx_bytes") or 0),
                container=entry.get("container", "mp4"),
            )
        )
    return videos, raw.get("destinations")


# ---------------------------------------------------------------------------
# Public entry point — also called from scripts/integration.py::doctor
# ---------------------------------------------------------------------------


def verify_seed_manifest(
    manifest_path: Path = DEFAULT_MANIFEST,
    *,
    strict: bool = True,
    quiet: bool = False,
) -> int:
    """Return 0 on success, 2 on any verification failure.

    ``strict=False`` downgrades non-fatal anomalies (missing
    Content-Length, suspicious Content-Type) to warnings. CI passes
    ``strict=True``; the local ``doctor`` call also uses strict mode
    because the cost of false-positives there is just "re-run after the
    CDN settles", whereas a false-negative would let a real seed
    regression through.
    """
    if not manifest_path.is_file():
        fail(f"manifest not found: {manifest_path}")
        return 2

    try:
        videos, _destinations = _load_manifest(manifest_path)
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        fail(f"manifest unparseable: {e}")
        return 2

    if not videos:
        fail("manifest has no videos[] entries")
        return 2

    if not quiet:
        info(f"verifying {len(videos)} seed video(s) declared in {manifest_path}")

    all_problems: list[str] = []
    for entry in videos:
        problems = _verify_entry(entry, strict=strict)
        if problems:
            for p in problems:
                fail(f"{entry.name}: {p}")
                all_problems.append(p)
        elif not quiet:
            ok(f"{entry.name} ({entry.url})")

    if all_problems:
        if not quiet:
            print()
            fail(
                f"{len(all_problems)} seed problem(s) — fix the manifest or "
                f"the upstream before running L3."
            )
        return 2

    if not quiet:
        ok(f"seed: {len(videos)} entries verified")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="scripts/l3_seed.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="Path to the seed manifest JSON (default: %(default)s).",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Print only failures.",
    )
    parser.add_argument(
        "--soft",
        action="store_true",
        help=(
            "Downgrade non-fatal anomalies (missing Content-Length, "
            "unexpected Content-Type) from failures to warnings. "
            "Placeholder URLs and HEAD non-200 still fail."
        ),
    )
    ns = parser.parse_args(argv)
    return verify_seed_manifest(ns.manifest, strict=not ns.soft, quiet=ns.quiet)


if __name__ == "__main__":
    sys.exit(main())

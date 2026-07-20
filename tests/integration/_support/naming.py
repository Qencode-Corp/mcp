"""Resource naming convention for L3 — every artefact is traceable to a run.

The ``payload`` parameter of ``transcode_video`` / ``start_encode2_raw`` is
echoed back by Qencode in status responses and callbacks; we use it as a
free-form tag so any leaked QA artefact can be matched to the test that
created it (and the commit it was running against).

Convention: ``{prefix}-{short_sha}-{test_slug}-{uuid8}``. Short enough to fit
any practical size limit, unique within and across runs, greppable. ``prefix``
is profile-driven via ``L3_TAG_PREFIX`` (``prodtest`` on prod, ``qa`` on QA);
keep it in sync with ``scripts/l3_cleanup.py``'s matcher.
"""

from __future__ import annotations

import os
import re
import uuid


def _short_sha() -> str:
    sha = (
        os.environ.get("GITHUB_SHA")
        or os.environ.get("L3_RUN_SHA")
        or "local"
    )
    return sha[:7]


_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slug(name: str) -> str:
    return _SLUG_RE.sub("-", name.lower()).strip("-")[:32] or "test"


_PREFIX_RE = re.compile(r"^[a-z0-9]{1,16}$")


def _prefix() -> str:
    # Profile-driven so prod artefacts read `prodtest-…` and QA `qa-…`. Kept
    # short and [a-z0-9] so the l3_cleanup matcher stays tight; bad values fall
    # back to a neutral tag rather than poisoning the regex.
    prefix = os.environ.get("L3_TAG_PREFIX", "qa")
    return prefix if _PREFIX_RE.match(prefix) else "qa"


def payload_tag(test_name: str) -> str:
    return f"{_prefix()}-{_short_sha()}-{_slug(test_name)}-{uuid.uuid4().hex[:8]}"

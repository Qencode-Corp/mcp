"""Per-run hard cap on transcoding jobs created by L3.

Defense against a faulty test (or a flake-retry loop) spinning up thousands
of jobs. The cap defaults to 30 — enough for ~3x the planned suite —
configurable via ``L3_JOB_BUDGET``. Once exhausted, ``charge`` raises a
``RuntimeError`` that the calling fixture surfaces as ``pytest.exit``.
"""

from __future__ import annotations

import os
import threading


class JobBudget:
    def __init__(self, cap: int) -> None:
        self.cap = cap
        self._count = 0
        self._lock = threading.Lock()

    def charge(self, n: int = 1) -> int:
        with self._lock:
            new_total = self._count + n
            if new_total > self.cap:
                raise RuntimeError(
                    f"L3 job budget exhausted: tried to create {n} more job(s), "
                    f"already at {self._count}/{self.cap}. "
                    f"Bump L3_JOB_BUDGET or investigate why so many jobs are being created."
                )
            self._count = new_total
            return new_total

    @property
    def used(self) -> int:
        return self._count


def from_env() -> JobBudget:
    cap = int(os.environ.get("L3_JOB_BUDGET", "30"))
    return JobBudget(cap=cap)

#!/usr/bin/env python3
"""Regenerate the description-hash pins in tool_description_hashes.json.

Recomputes the SHA-256 of each tool description from the reviewed
tools_list snapshot. Run after an intentional description change, alongside
scripts/regen_tools_snapshot.py (which is authoritative for what we've
reviewed). See tests/protocol/test_tool_description_hashes.py.

    python scripts/regen_description_hashes.py            # rewrite the file in place
    python scripts/regen_description_hashes.py --print    # print the hashes object only
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "tests" / "protocol" / "tools_list.snapshot.json"
HASHES = ROOT / "tests" / "protocol" / "tool_description_hashes.json"


def compute() -> dict[str, str]:
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    tools = snap["tools"] if isinstance(snap, dict) and "tools" in snap else snap
    return {
        t["name"]: hashlib.sha256((t.get("description") or "").encode("utf-8")).hexdigest()
        for t in tools
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--print",
        action="store_true",
        dest="print_only",
        help="print the hashes object instead of rewriting the file",
    )
    args = parser.parse_args()

    hashes = dict(sorted(compute().items()))
    if args.print_only:
        print(json.dumps(hashes, indent=2, sort_keys=True))
        return

    payload = json.loads(HASHES.read_text(encoding="utf-8"))
    payload["hashes"] = hashes
    HASHES.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {HASHES}")


if __name__ == "__main__":
    main()

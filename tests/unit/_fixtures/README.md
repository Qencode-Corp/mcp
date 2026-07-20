# `tests/unit/_fixtures/`

Captured real Qencode / portal responses for **parse-only** L2 tests — no HTTP, no side effects.

## Status

Directory is reserved; fixture JSON files are added as L2 hybrid tests land. Hand-written fakes live in `tests/unit/_fakes/` (`FakeQencode`).

## Rules

- **Sanitise secrets** before commit (`task_token`, `session_token`, API keys → `…redacted…`).
- **Do not** put L3-only data here — use `tests/integration/_seed/` instead.

## Adding a fixture

1. Capture response body from an L3 run (or `integration.py qa capture`).
2. Redact credentials.
3. Add JSON here; reference it from a unit test.

Optional shared loader (when ≥2 tests need it):

```python
from pathlib import Path
import json

_FIXTURES = Path(__file__).resolve().parent


def load_fixture(name: str) -> dict:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))
```

"""Per-invocation usage analytics for the MCP server (QCD-4520).

This package is entirely OPT-IN: when ``config.usage_tracking_active`` is
False (the default — no ``CLICKHOUSE_DSN``) nothing here runs, opens a
socket, or adds latency. See the individual modules:

* :mod:`.events`      — the immutable row model + exception → outcome mapping
                        + the salted one-way hash of the token ``sub``.
* :mod:`.descriptors` — per-tool extraction of *safe* argument descriptors
                        (never raw URLs / tokens / full args).
* :mod:`.payloads`    — debug blobs for ``args_json`` / ``result_json`` /
                        ``error_message`` (URLs kept; credential values redacted).
* :mod:`.sink`        — where rows go (ClickHouse over HTTP, or a no-op).
* :mod:`.emitter`     — the bounded queue + background batch writer.
* :mod:`.instrument`  — the ``MCPServer.call_tool`` hook that ties it together.
"""

from __future__ import annotations

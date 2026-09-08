# Glama directory listing (Servers catalog)

The production connector is OAuth streamable HTTP at
`https://mcp.qencode.com/mcp`. Clients must not run this inspect process.

[awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers) and
[Glama Servers](https://glama.ai/mcp/servers/Qencode-Corp/mcp) require a
**Glama release**: a container that starts and answers `initialize` +
`tools/list` over **stdio**. That is a different catalog from the hosted
[Connector](https://glama.ai/mcp/connectors/com.qencode/qencode) (already
healthy). Connector scores do not transfer.

`qencode-mcp-inspect` / `python -m qencode_mcp.inspect` is the catalog
entrypoint:

- Dummy env so `config.py` can import (no secrets in the image).
- Same tool / prompt / resource registrations as production.
- Every `tools/call` is refused and points at `https://mcp.qencode.com/mcp`.

This is **not** an API-key stdio mode and **not** a way to run Qencode locally
without OAuth.

## Local smoke

```bash
# after pip install -e ".[dev]"
python -m qencode_mcp.inspect
# or: qencode-mcp-inspect
```

```bash
NO_NETWORK=1 pytest -q tests/protocol/test_inspect_stdio.py tests/unit/test_inspect.py
```

Optional Docker:

```bash
docker build -t qencode-mcp-inspect .
docker run -i --rm qencode-mcp-inspect
```

Do not put `AS_ISSUER`, portal URLs, or `MCP_RS_PRIVATE_KEY_PEM` in the image.

## Glama admin (after this is on `main`)

1. Sign in as the `glama.json` maintainer (`denistyapkin-qencode`).
2. Open [the server](https://glama.ai/mcp/servers/Qencode-Corp/mcp) → **Sync Server**.
3. Open [Dockerfile admin](https://glama.ai/mcp/servers/Qencode-Corp/mcp/admin/dockerfile).
4. Point the build at this `Dockerfile`, CMD `qencode-mcp-inspect` (stdio).
   No production secrets.
5. **Build & Release** (or Deploy, then Make Release) with a version such as
   `1.1.0`. A GitHub Release is not required.
6. Confirm a letter grade on
   [the score page](https://glama.ai/mcp/servers/Qencode-Corp/mcp/score)
   (any grade is enough for the awesome-list).
7. Comment on the awesome-mcp-servers PR that the score is evaluated.

Guide: [How to make a release](https://glama.ai/blog/2026-03-15-how-to-make-a-release).
Stuck: [Glama Discord](https://glama.ai/discord) or `support@glama.ai`.

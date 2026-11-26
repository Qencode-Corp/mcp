# Local development — Resource Server

Run the MCP Resource Server on your machine against QA (or a local portal stub). There is **no offline mode** — every startup requires live AS + portal endpoints and a signing key the portal trusts.

## Prerequisites

```bash
uv venv && uv pip install -e ".[dev]"
```

Generate an ES256 key pair if you don't have one deployed yet:

```bash
python scripts/oauth_generate_signing_key.py --out envconf/mcp_rs_key.pem
```

Register the **public** key with portal-qa (JWKS must match what the RS serves — see below).

## Required environment variables

All vars below are required at startup unless noted. The process exits if any required value is missing (`src/qencode_mcp/config.py`).

| Variable | Example (QA) | Purpose |
| -------- | -------------- | ------- |
| `AS_ISSUER` | `https://auth-qa.qencode.com` | OAuth AS issuer; JWT `iss` validator |
| `MCP_RESOURCE_URL` | `https://mcp-qa.qencode.com` or `http://localhost:8080` | Public RS URL; JWT `aud` and resource indicator |
| `PORTAL_DERIVE_URL` | `https://portal-qa.qencode.com/internal/mcp/derive-session-token` | Portal bridge for transcoding session tokens |
| `PORTAL_STORAGE_DERIVE_URL` | *(optional)* | Media Storage bridge. Defaults to `PORTAL_DERIVE_URL` with `derive-session-token` replaced by `derive-storage-access`. |
| `PORTAL_LIVESTREAM_DERIVE_URL` | *(optional)* | Live streaming bridge. Same swap, path `derive-livestream-access`. |
| `PORTAL_DERIVE_TIMEOUT` | *(optional, default `30`)* | HTTP timeout in seconds for portal derive POSTs |
| `MCP_RS_PRIVATE_KEY_PEM` *or* `MCP_RS_PRIVATE_KEY_PEM_FILE` | PEM string or path | ES256 key for RS → portal JWTs |
| `AS_JWKS_URL` | *(default)* `{AS_ISSUER}/.well-known/jwks.json` | AS public keys |
| `QENCODE_API_BASE` | *(default)* `https://api.qencode.com` | Qencode API base URL |
| `MCP_INSTANCE_ID` | *(default)* `mcp-default` | Instance id in derive JWT |
| `HTTP_HOST` | *(default)* `0.0.0.0` | Bind address |
| `HTTP_PORT` | *(default)* `8080` | Listen port |
| `OPENAI_APPS_CHALLENGE_TOKEN` | *(optional)* | When set, served at `/.well-known/openai-apps-challenge` |
| `GLAMA_MAINTAINER_EMAIL` | *(optional; unset → 404)* | Glama claim email(s) at `/.well-known/glama.json`. Alias: `GLAMA_MAINTAINER_EMAILS` |
| `QENCODE_PLAYER_LICENSE_KEY` | *(optional; set per deployment)* | Public fallback player site-key used when the portal returns no per-user `player_license_key`. No default in code |

### QA profile shortcut

For L3-style values, source the committed profile and add your PEM:

```bash
set -a; . tests/integration/env.qa; set +a
export MCP_RS_PRIVATE_KEY_PEM_FILE=envconf/mcp_rs_key.pem
```

See `tests/integration/README.md` for PEM setup (`envconf/mcp_rs_key.pem`, chmod 600).

## Start the server

```bash
qencode-mcp
# or: python -m qencode_mcp
```

### Local URL vs `MCP_RESOURCE_URL`

`TransportSecuritySettings.allowed_hosts` is derived from `MCP_RESOURCE_URL`. If you bind to `localhost:8080` but `MCP_RESOURCE_URL` still says `https://mcp-qa.qencode.com`, streamable-HTTP clients hitting `http://127.0.0.1:8080/mcp` get **400 Bad Request**. For purely local testing, set:

```bash
export MCP_RESOURCE_URL=http://localhost:8080
```

OAuth clients must then use that same URL as the MCP endpoint (and the AS must issue tokens with matching `aud`).

## RS public endpoints

| Path | Purpose |
| ---- | ------- |
| `/mcp` | Streamable HTTP MCP transport (OAuth required) |
| `/.well-known/oauth-protected-resource` | Protected Resource Metadata (RFC 9728) |
| `/.well-known/jwks.json` | RS public key for portal derive JWT verification |
| `/.well-known/glama.json` | Glama connector ownership claim (set `GLAMA_MAINTAINER_EMAIL`; unset → 404) |
| `/.well-known/openai-apps-challenge` | OpenAI Apps domain verification (404 unless token is set) |

Portal team must fetch JWKS from your RS after key rotation. Cache TTL on portal side is ~5 minutes (`tests/integration/ASSUMPTIONS.md`).

## Smoke without MCP HTTP

To exercise tools against live QA **without** a browser OAuth token:

```bash
python scripts/integration.py qa doctor
python scripts/integration.py qa cheap
```

## Tool behavior note (`encoder_version`)

`transcode_video` injects `encoder_version` when the caller omits it: `2` by default, `1` when any output is `vmaf`. Stitch jobs use `start_encode2_raw` with `encoder_version: 2` per `qencode://recipe/stitching`.

`start_encode2_raw` does **not** auto-inject — always set `encoder_version` in the query (v2 for `smart_thumbnail`, `ai_detection`, `video_intelligence`, `m4a`, etc.). See `qencode://docs/gotchas` §8.

## Lint and offline tests

```bash
ruff check src/ scripts/
NO_NETWORK=1 pytest -q
```

Full test-layer overview: [`docs/testing.md`](testing.md).

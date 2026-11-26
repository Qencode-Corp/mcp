# Qencode OAuth 2.1 Authorization Server — Specification

**Audience:** Qencode portal / auth engineering team.
**Owner:** _TBD_
**Status:** Draft
**Last updated:** 2026-05-06 (review feedback applied: metadata auth methods, token-endpoint client auth, clock-skew formulation)

This document specifies the OAuth 2.1 Authorization Server (AS) that the Qencode portal must expose so the public Qencode MCP server (Resource Server, RS) at `mcp.qencode.com` can be used by any MCP-compatible AI client — Claude Desktop, Claude Code, Cursor, Cline, ChatGPT desktop, custom agents — and listed in Anthropic's MCP connector directory.

The spec is **client-agnostic by design.** It conforms to the MCP authorization specification, OAuth 2.1, and the underlying RFCs. No vendor-specific extensions.

---

## 1. Goals & non-goals

### Goals
- Let any MCP client authenticate a Qencode user and obtain a token to call MCP tools on their behalf.
- Conform to MCP authorization spec → eligible for Anthropic connector directory and works with all OAuth 2.1 MCP clients out of the box.
- Use the existing Qencode portal session as the user identity source — no new login UI for users already signed in.
- Keep Qencode API keys inside the portal. The MCP server never sees raw API keys; it derives short-lived Qencode session tokens via an internal endpoint.

### Non-goals
- Generic SSO / SAML federation. (Out of scope for this iteration.)
- OAuth for first-party Qencode portal features. (This is for third-party MCP clients.)
- Multi-account-per-user or org-switching. (Single Qencode project per OAuth grant in v1.)

---

## 2. Standards & conformance

The AS MUST conform to:

| Standard | Used for |
| -------- | -------- |
| OAuth 2.1 (draft-ietf-oauth-v2-1) | Core flows |
| RFC 7636 (PKCE) | Mandatory for all clients, S256 only |
| RFC 8414 | Authorization Server Metadata |
| RFC 9728 | Protected Resource Metadata (on RS, not AS) |
| RFC 7591 | Dynamic Client Registration |
| RFC 7592 | Dynamic Client Management (optional but recommended) |
| RFC 8707 | Resource Indicators (audience binding) |
| RFC 7009 | Token revocation |
| RFC 7662 | Token introspection (optional, see §6) |
| OpenID Connect Core 1.0 | ID token issuance, `/userinfo`, `nonce` |
| OpenID Connect Discovery 1.0 | `/.well-known/openid-configuration` |
| MCP Authorization spec (2025-06-18 or later) | Overall flow shape |

The AS MUST pass the OpenID Foundation conformance test suite (Basic OP profile) before public launch. Failing edge cases — clock skew handling, key rotation grace, claim normalization — are exactly the bugs the suite catches and they are silent in production until they aren't.

The AS MUST NOT support:
- The Implicit grant.
- Resource Owner Password Credentials grant.
- `plain` PKCE (only `S256`).
- HTTP (TLS only, with HSTS).

---

## 3. Architecture

```
┌─────────────────┐                                         ┌──────────────────────┐
│  MCP client     │  1. fetch /.well-known/oauth-protected  │   MCP server (RS)    │
│  (Claude/Cursor/│ ──────────────────────────────────────► │   mcp.qencode.com    │
│   any agent)    │  2. discover AS                         │                      │
└────────┬────────┘                                         └──────────┬───────────┘
         │                                                             │
         │ 3. /.well-known/oauth-authorization-server                  │
         │ 4. POST /oauth/register (Dynamic Client Registration)       │
         │ 5. browser → /oauth/authorize → user consents               │
         │ 6. POST /oauth/token (code + PKCE → access+refresh)         │
         ▼                                                             │
┌─────────────────────────────────┐                                    │
│  Qencode AS (portal)            │ ◄──── 7. internal: exchange MCP    │
│  auth.qencode.com               │       access_token for Qencode     │
│  - Reuses portal user session   │       session token                │
│  - Issues signed JWTs           │                                    │
└────────────┬────────────────────┘                                    │
             │                                                         │
             │ 8. RS calls portal internal API to derive               │
             │    short-lived Qencode session_token per request        │
             └─────────────────────────────────────────────────────────┘
```

**Roles:**
- **Authorization Server (AS):** new endpoints served from `auth.qencode.com`. The OAuth `issuer` baked into JWTs and discovery metadata is `https://auth.qencode.com` — this is final and MUST NOT change after launch.
- **Resource Server (RS):** existing/planned MCP server at `mcp.qencode.com`.
- **Identity backend:** existing portal user store; the AS reuses portal login state.
- **API key store:** existing portal-managed Project API keys; the RS never sees them directly.

### 3.1 Sign-in UI: reuse portal, don't duplicate

`auth.qencode.com` and `portal.qencode.com` MUST share a single signed-in session so the existing portal sign-in form is the only login UI users ever see. The OAuth flow does NOT render its own login page.

**Implementation:**

- **Cookie domain:** the portal session cookie MUST be issued with `Domain=.qencode.com` (leading dot, registrable-domain scope), `Secure`, `HttpOnly`, `SameSite=Lax`. This makes the same session usable on both `auth.*` and `portal.*`.
  - If the portal currently scopes the cookie to `portal.qencode.com` only, a one-time migration to `.qencode.com` is required. Plan a session-rolling deploy; existing sessions will be re-issued on next login.
- **Login redirect:** when `auth.qencode.com/oauth/authorize` is hit without a valid session cookie, redirect to `https://portal.qencode.com/login?return_to=<full /oauth/authorize URL>` with the `return_to` URL-encoded. After successful login, the portal MUST validate `return_to` is a same-registrable-domain URL (defense against open-redirect) and 302 the browser back.
- **Consent screen:** rendered at `auth.qencode.com/oauth/consent` using the portal's design system / shared component library — same look and feel, but the screen is OAuth-specific (lists requesting client + scopes + project picker; not a login form).
- **CSRF tokens:** MUST be per-host (separate token pool for `auth.*` and `portal.*`). Do NOT share CSRF tokens across hostnames.
- **No iframes/embeds.** The login UI MUST be served on the actual hostname the user can verify in the address bar.

**What gets reused:** login template + components, password hashing, MFA, password reset, account lockout, email verification, suspended-account handling, the user store. **What's net-new:** OAuth endpoints, the consent screen, and the connected-apps management page (see §4.10).

---

## 4. Endpoints to build (Authorization Server)

All endpoints are HTTPS, TLS 1.2+. CORS allowed where the spec requires it (metadata, registration, token).

### 4.1 `GET /.well-known/oauth-authorization-server`

RFC 8414 metadata. CORS: `*`. Cache: 24h. Served alongside `/.well-known/openid-configuration` (§4.10) — most fields overlap; both must be served and stay in sync.

**Response (example):**
```json
{
  "issuer": "https://auth.qencode.com",
  "authorization_endpoint": "https://auth.qencode.com/oauth/authorize",
  "token_endpoint": "https://auth.qencode.com/oauth/token",
  "userinfo_endpoint": "https://auth.qencode.com/oauth/userinfo",
  "registration_endpoint": "https://auth.qencode.com/oauth/register",
  "revocation_endpoint": "https://auth.qencode.com/oauth/revoke",
  "jwks_uri": "https://auth.qencode.com/.well-known/jwks.json",
  "response_types_supported": ["code"],
  "grant_types_supported": ["authorization_code", "refresh_token"],
  "code_challenge_methods_supported": ["S256"],
  "token_endpoint_auth_methods_supported": ["none", "client_secret_basic"],
  "revocation_endpoint_auth_methods_supported": ["none", "client_secret_basic"],
  "id_token_signing_alg_values_supported": ["RS256"],
  "subject_types_supported": ["public"],
  "claims_supported": [
    "sub", "iss", "aud", "exp", "iat", "auth_time", "nonce",
    "email", "email_verified", "name", "preferred_username",
    "qencode_project_id", "qencode_account_id"
  ],
  "scopes_supported": [
    "openid",
    "profile",
    "email",
    "offline_access",
    "transcoding:read",
    "transcoding:write"
  ],
  "service_documentation": "https://docs.qencode.com/integrations/mcp"
}
```

### 4.2 `POST /oauth/register` — Dynamic Client Registration (RFC 7591)

REQUIRED. Allows any MCP client to self-register without manual coordination. CORS: `*`. Unauthenticated.

**Request:**
```json
{
  "client_name": "Claude Desktop",
  "redirect_uris": ["http://localhost:33418/callback"],
  "grant_types": ["authorization_code", "refresh_token"],
  "response_types": ["code"],
  "token_endpoint_auth_method": "none",
  "scope": "transcoding:read transcoding:write offline_access"
}
```

**Response (201):**
```json
{
  "client_id": "qmcp_pub_<random>",
  "client_id_issued_at": 1746288000,
  "redirect_uris": ["http://localhost:33418/callback"],
  "token_endpoint_auth_method": "none",
  "grant_types": ["authorization_code", "refresh_token"],
  "response_types": ["code"]
}
```

Notes:
- Public clients (most MCP clients): `token_endpoint_auth_method: "none"`, no client secret. PKCE replaces secret.
- Allow `redirect_uris` of form `http://localhost:*/callback` and `http://127.0.0.1:*/callback` for desktop clients (RFC 8252).
- Allow custom-scheme redirects (e.g., `cursor://oauth/callback`) for clients that use them.
- Reject `redirect_uris` over plain `http` to non-loopback addresses.
- Rate limit: per-IP, e.g., 30/hour. Auto-prune unused registrations after 30 days.

### 4.3 `GET /oauth/authorize`

Standard OAuth 2.1 authorization endpoint. Does NOT render a login form — delegates to the portal login (see §3.1) — and renders the consent screen.

**Required query params:**
- `response_type=code`
- `client_id`
- `redirect_uri` (must exactly match a registered URI)
- `code_challenge` (S256 only)
- `code_challenge_method=S256`
- `state` (echo back)
- `scope`
- `resource` (RFC 8707) — MUST be `https://mcp.qencode.com`. AS MUST reject if missing or unrecognized.

**Conditionally required:**
- `nonce` — REQUIRED when `scope` contains `openid` (per OIDC Core 1.0 §3.1.2.1). The AS MUST bind this nonce to the authorization code and echo it in the issued ID token's `nonce` claim. Used by the client to prevent token replay.

**Optional (OIDC):**
- `prompt` — values: `none` (silent re-auth, error if user interaction required), `login` (force re-authentication), `consent` (force re-display of consent screen even if previously granted). Default: re-prompt for consent on every grant in v1; we may relax this once we have well-established trusted clients.
- `max_age` — seconds; if user's `auth_time` is older, force re-authentication.
- `login_hint` — email address suggestion to pre-fill on the portal login form.

**Behavior:**
1. **Validate the request first** (before any redirect) — `client_id` must be a registered DCR client; `redirect_uri` must exactly match one registered for that client; `code_challenge_method` must be `S256`; `scope` values must all be in `scopes_supported`; `resource` must be `https://mcp.qencode.com`. On any of these, render an HTML error page (do NOT redirect to `redirect_uri` — those errors might be attacker-controlled).
2. **Check for a portal session** via the shared `.qencode.com` cookie:
   - **No session →** 302 to `https://portal.qencode.com/login?return_to=<URL-encoded current /oauth/authorize URL>`. After login, portal redirects back. The `auth.qencode.com` side MUST re-validate the request from query params on return — never trust state carried in the redirect beyond the original query string.
   - **Has session →** continue.
3. **Show consent screen** at `auth.qencode.com/oauth/consent`: client name (from DCR record, NOT from a query param — never echo attacker-controlled strings as "trusted"), requested scopes in plain English, **the Qencode Project this grant will use** (defaults to the user's current/last-used project, with a picker if the user has multiple).
   - Example: "Claude Desktop wants to: submit transcoding jobs, read job status. Using project: _MyVideos_ [change project] [Allow] [Deny]"
   - Form submission MUST be CSRF-protected with a token bound to `auth.qencode.com`.
4. **On approve →** 302 to `redirect_uri?code=<code>&state=<state>`.
5. **On deny →** 302 to `redirect_uri?error=access_denied&state=<state>`.

**Authorization code:** opaque, single-use, 60-second TTL. Bound to `client_id`, `redirect_uri`, `code_challenge`, `resource`, `user_id`, `project_id`, `granted_scopes`. Storing as a server-side record keyed by an unguessable ID (NOT a self-encoded JWT) is required so revocation on reuse is trivial.

**Errors:** for valid `client_id` + `redirect_uri`, use OAuth 2.1 error redirects (`error=access_denied`, `invalid_request`, `invalid_scope`). For invalid `client_id` or `redirect_uri` mismatch, render an HTML error page on `auth.qencode.com` itself (NEVER redirect to an unverified URI).

### 4.4 `POST /oauth/token`

Authorization code exchange and refresh. `Content-Type: application/x-www-form-urlencoded`. CORS: `*`.

**Client authentication (read first):**

OAuth 2.1 supports two client authentication modes at this endpoint; we support both per §4.1's `token_endpoint_auth_methods_supported`:

| Mode | When | How `client_id` is sent |
| ---- | ---- | ----------------------- |
| `none` | **Public clients** (no client secret — typical MCP clients: Claude Desktop, Cursor, Cline, ChatGPT desktop, custom agents). Authentication relies on PKCE. | `client_id=<id>` in the **request body** (form field). NO `Authorization` header. |
| `client_secret_basic` | **Confidential clients** (server-to-server integrations registered with a client secret). | HTTP `Authorization: Basic base64(URL-encode(client_id) ":" URL-encode(client_secret))` header. **`client_id` MUST NOT be repeated in the body** when Basic is used (RFC 6749 §2.3.1). |

The AS MUST NOT support `client_secret_post` (deprecated by OAuth 2.1). If a request includes `client_secret` in the body, reject with `invalid_request`.

The same authentication rules apply at `/oauth/revoke` (§4.5) and at `/oauth/token` for the refresh flow.

**Code exchange request (public client, form-encoded):**
```
grant_type=authorization_code
code=<code>
redirect_uri=<must match>
client_id=<client_id>
code_verifier=<plaintext verifier>
resource=https://mcp.qencode.com
```

**Code exchange request (confidential client):**
```
Authorization: Basic <base64(client_id:client_secret)>

grant_type=authorization_code
code=<code>
redirect_uri=<must match>
code_verifier=<plaintext verifier>
resource=https://mcp.qencode.com
```
(Note: no `client_id` in the body when Basic is used.)

**Response (200, OAuth-only — no `openid` scope):**
```json
{
  "access_token": "<JWT>",
  "token_type": "Bearer",
  "expires_in": 3600,
  "refresh_token": "<opaque>",
  "scope": "transcoding:read transcoding:write offline_access"
}
```

**Response (200, with `openid` scope — adds `id_token`):**
```json
{
  "access_token": "<JWT>",
  "token_type": "Bearer",
  "expires_in": 3600,
  "refresh_token": "<opaque>",
  "id_token": "<JWT>",
  "scope": "openid email offline_access transcoding:read transcoding:write"
}
```

**Refresh request:**
```
grant_type=refresh_token
refresh_token=<opaque>
client_id=<client_id>
resource=https://mcp.qencode.com
scope=<optional, must be subset of original>
```

On refresh, if the original grant included `openid`, the AS MUST issue a fresh `id_token` along with the new access token. The new `id_token`'s `nonce` claim is omitted (no nonce on refresh, per OIDC); `auth_time` reflects the original authentication.

**Behavior:**
- Validate PKCE: `BASE64URL(SHA256(code_verifier)) == code_challenge`.
- Validate `redirect_uri` matches the one used at `/authorize`.
- Validate `resource` claim matches the one bound to the code.
- If `openid` scope was granted, mint an ID token (§5.3) including the original `nonce`.
- **Refresh token rotation:** every refresh issues a NEW refresh token and invalidates the old one. Detection of reuse → revoke the entire token family + log security event.
- Access token TTL: **1 hour**.
- ID token TTL: **1 hour** (matches access token).
- Refresh token TTL: **30 days** sliding (extends on use). There is no absolute lifetime: a connector that keeps refreshing is not force-expired. If a grant has had no successful refresh for 30 days, the next refresh still succeeds (a failed refresh is what makes the client show "connection stopped working") but the new 1-hour access token carries `reauth_required: true` and the 30-day window does not slide. Only a new interactive login clears the claim and restarts the window. While the claim is set, the MCP RS refuses every tool call (§5.1).

### 4.5 `POST /oauth/revoke` (RFC 7009)

Allows clients to revoke a refresh or access token (e.g., user clicks "disconnect" in the agent).

```
token=<token>
token_type_hint=refresh_token|access_token
client_id=<client_id>
```

Returns 200 on success (and on unknown tokens, per spec).

### 4.6 `POST /oauth/introspect` (RFC 7662) — deferred to post-v1

Not implemented in v1 and intentionally NOT advertised in `/.well-known/oauth-authorization-server` (§4.1) — the RS verifies JWTs locally via JWKS. Section retained for future reference: if a future RS or third-party integration needs introspection, add `introspection_endpoint` + `introspection_endpoint_auth_methods_supported` back to the metadata at that time. Auth scheme would be a portal-internal credential, not the public `client_id`.

### 4.7 `GET /.well-known/jwks.json`

JWKS publishing the AS's signing public keys. Cache: 24h. Rotate keys at least quarterly with overlapping validity windows. Both access tokens AND ID tokens are signed with keys from this JWKS — one rotation pipeline.

### 4.8 `GET /oauth/userinfo` (OIDC Core 1.0 §5.3)

Returns identity claims about the user identified by the access token. Required for OIDC. CORS: `*`.

**Request:**
```
GET /oauth/userinfo HTTP/1.1
Host: auth.qencode.com
Authorization: Bearer <access_token>
```

`POST` MUST also be supported (form-encoded body or no body), per the OIDC spec.

**Response (200):**
```json
{
  "sub": "user_a1b2c3d4",
  "email": "jane.doe@example.com",
  "email_verified": true,
  "name": "Jane Doe",
  "preferred_username": "jane.doe",
  "qencode_account_id": "acc_xxx",
  "qencode_project_id": "proj_yyy"
}
```

**Behavior:**
- Validate the access token (signature, `exp`, `aud`).
- Audience: the access token presented here MUST have `aud` either including `https://auth.qencode.com` or specifically permitting the userinfo endpoint. Recommended approach: `aud` claim is an array `["https://mcp.qencode.com", "https://auth.qencode.com/oauth/userinfo"]` so the same access token works at both the RS and userinfo. Alternative (cleaner): mint a separate, narrower token for userinfo on the rare occasion it's needed — but this complicates the flow, skip for v1.
- Returned claims are filtered by the granted scopes:
  - Always: `sub`.
  - If `profile`: `name`, `preferred_username`.
  - If `email`: `email`, `email_verified`.
  - Always (custom): `qencode_account_id`, `qencode_project_id` — these aren't standard OIDC claims; document them in `claims_supported` (§4.1) and on `docs.qencode.com/integrations/mcp`.
- Errors: `401 WWW-Authenticate: Bearer error="invalid_token"` for bad/expired tokens. `403` if the access token lacks `openid` scope (or the necessary `profile`/`email` scopes for the requested fields).

### 4.9 `GET /.well-known/openid-configuration` (OIDC Discovery 1.0)

Same metadata document as §4.1 but served at the OIDC Discovery path. Both paths MUST return identical JSON. Some clients look at one, some at the other; serving both is mandatory.

Implementation: serve a single JSON blob from one handler, mounted at both URLs. Don't maintain two copies.

### 4.10 User-facing pages

| Page | Hostname | Purpose |
| ---- | -------- | ------- |
| Sign-in form | `portal.qencode.com/login` | Existing — reused as-is. The OAuth flow redirects here when no shared session exists. |
| Consent screen | `auth.qencode.com/oauth/consent` | New. Lists requesting client, requested scopes, project picker. Submitted form returns the user to `redirect_uri`. |
| Connected applications | `portal.qencode.com/account/connected-apps` | New. Lists all OAuth clients the user has granted, scopes, last-used time, [Revoke] button. Lives in the portal because that's where users go for account management. |
| User audit log | `portal.qencode.com/account/security` | New (or appended to existing security page). Authorize, revoke, refresh failures, with timestamps and client names. |

The connected-apps page calls a portal-internal API that wraps `/oauth/revoke` (§4.5) for the revoke action, so the same revocation path is exercised whether the user clicks Disconnect in their AI client or in the portal.

---

## 5. Token model

### 5.1 Access token (JWT, RS256 signed)

```json
{
  "iss": "https://auth.qencode.com",
  "sub": "user_<uuid>",
  "aud": [
    "https://mcp.qencode.com",
    "https://auth.qencode.com/oauth/userinfo"
  ],
  "exp": 1746291600,
  "iat": 1746288000,
  "jti": "<unique>",
  "scope": "openid email transcoding:read transcoding:write",
  "client_id": "qmcp_pub_<id>",
  "qencode": {
    "project_id": "<uuid>",
    "account_id": "<uuid>"
  }
}
```

The `aud` claim is an array (decision I) so the same access token works both at the MCP RS and at the AS's `/userinfo` endpoint without minting a second token.

**Required validations at the RS:**
- Signature against published JWKS.
- `iss == https://auth.qencode.com`.
- `aud` array MUST include `https://mcp.qencode.com` (defense against accidentally accepting an ID token, which has `aud = client_id`).
- `exp` in the future, `iat` in the past.
- `scope` covers the operation being performed.
- If `reauth_required` is true (top-level or under `qencode`), do not run the tool body, the transcode, or the portal derive. Return a normal tool result (`isError` false) with one fixed message: `This Qencode connector has been idle for 30 days and the user must sign in again. Do not retry until they do.` Do not refuse `tools/list`: the client must keep the connector. The claim is absent (or false) on a normal token and is cleared only by a new interactive login.

The RS uses `qencode.project_id` to know which Qencode Project context to act in. The grant is bound to exactly one project (decision D); to switch projects, the user re-authorizes the client.

### 5.2 Refresh token

Opaque (NOT a JWT). Stored server-side, bcrypt-hashed. Bound to: `user_id`, `client_id`, `project_id`, `resource`, family ID for rotation tracking. Idle window: 30 days from the last successful refresh that was not itself an idle refresh. An idle refresh still rotates and still returns a 1-hour access token, but that token has `reauth_required: true` and the window stays expired until the user signs in again.


### 5.3 ID token (JWT, RS256 signed) — OIDC

Issued only when the granted scopes include `openid`. The ID token's audience is the **client**, not the resource server — its purpose is to tell the client who logged in.

```json
{
  "iss": "https://auth.qencode.com",
  "sub": "user_<uuid>",
  "aud": "qmcp_pub_<client_id>",
  "exp": 1746291600,
  "iat": 1746288000,
  "auth_time": 1746287900,
  "nonce": "<echoed from authorize request>",
  "azp": "qmcp_pub_<client_id>",
  "email": "jane.doe@example.com",
  "email_verified": true,
  "name": "Jane Doe",
  "preferred_username": "jane.doe",
  "qencode_account_id": "acc_<uuid>",
  "qencode_project_id": "proj_<uuid>"
}
```

**Required validations at the client** (per OIDC Core 1.0 §3.1.3.7):
- Signature against published JWKS, alg = `RS256`.
- `iss == https://auth.qencode.com`.
- `aud` includes the client's own `client_id`.
- `azp == client_id` if multiple audiences are present.
- `exp` in the future; `iat` not skewed unreasonably (~60s tolerance).
- `nonce` matches the value the client sent at `/authorize`.
- `auth_time` recent enough if `max_age` was requested.

**Claim-by-scope mapping:**
- `openid` (always): `iss`, `sub`, `aud`, `exp`, `iat`, `auth_time`, `nonce`, `azp`.
- `+ profile`: `name`, `preferred_username`.
- `+ email`: `email`, `email_verified`.
- Always (Qencode-specific, namespaced): `qencode_account_id`, `qencode_project_id`. Documented in `claims_supported`.

**`sub` MUST be stable** across logins for a given user — it's `user_<uuid>` (the portal's internal user ID), never the email (emails change).

**Subject types:** `public` only — every client sees the same `sub` for a given user. We are not implementing pairwise (per-client) subjects in v1; revisit if a client needs the privacy guarantee.

**ID token vs. access token — DO NOT CONFUSE:**
- ID tokens are FOR the client to read identity claims. They MUST NOT be sent to the RS as a Bearer token.
- Access tokens are FOR the RS to authorize tool calls. The client MUST NOT inspect them; it should treat them as opaque even though they happen to be JWTs.
- The RS MUST reject any token whose `aud` does not include `https://mcp.qencode.com` — defends against a confused client mistakenly sending an ID token.

---

## 6. Bridging to Qencode's existing API auth

The MCP server still needs a Qencode session token (the thing returned by `/v1/access_token`) to call the public Qencode API. The portal MUST expose an **internal-only** endpoint that derives a session token from an authenticated MCP-server request, without ever exposing the user's API key to the MCP server.

### 6.1 `POST /internal/mcp/derive-session-token`

- **Reachability:** internal-only. Bound to a private network / VPC interface; firewall rule restricts source IPs to the MCP server's egress range. NOT routable from the public internet.
- **Caller:** the Qencode MCP server (Resource Server) only.
- **Auth scheme:** signed JWT in `Authorization: Bearer <jwt>` (see §6.2 below). NOT a static API key, NOT an OAuth-issued user token, NOT mTLS in v1.
- **Input (JSON body):**
  ```json
  {
    "user_sub": "user_<uuid>",
    "project_id": "proj_<uuid>"
  }
  ```
  Both values come from the verified MCP user access token (§5.1) — the RS extracts them and forwards. The portal MUST NOT trust these values without first validating the request JWT.
- **Behavior:** the portal looks up the API key registered for `(user_sub, project_id)`, ensures the user is still active and has access to that project, calls Qencode's existing `POST /v1/access_token`, and returns the session token + expiry. It also returns the per-user Qencode Player license key so the inline player widget can use a per-user key instead of a single shared env key.
- **Output:**
  ```json
  {
    "session_token": "<qencode_session_token>",
    "player_license_key": "<qencode_player_license_key>",
    "expires_at": "2026-05-07T16:00:00Z"
  }
  ```
  `player_license_key` is a **public** client-side site-key (like a reCAPTCHA site-key), NOT a credential — the RS hands it to the client-side player widget. It is OPTIONAL: when absent (older portal, or a project without a dedicated MCP player), the RS falls back to the shared `QENCODE_PLAYER_LICENSE_KEY` env key.
- **Error responses:**
  - `401` — request JWT invalid (signature, exp, aud, jti reuse).
  - `403` — user no longer has access to the project, project deleted, account suspended.
  - `404` — user or project not found.
  - `429` — rate-limited (per-instance fairness; prevents one MCP pod from exhausting portal capacity).
  - `5xx` — upstream `/v1/access_token` failure; RS retries with backoff.

This keeps API keys inside the portal. The RS caches the returned `session_token` in-process per `(user_sub, project_id)` until ~60 seconds before `expires_at`, then re-derives. Storage and live (§6.3) are not cached.

### 6.2 Auth scheme: signed JWT (ES256)

The MCP server authenticates each call to the internal endpoint with a short-lived, asymmetrically signed JWT. The portal validates against the RS's published JWKS — the same pattern already used for the OAuth signing keys.

#### 6.2.1 RS-side: minting

The MCP server (`mcp.qencode.com`) holds an ES256 signing key pair. Public keys are published at:

```
https://mcp.qencode.com/.well-known/jwks.json
```

Per-request, the RS mints:

```json
{
  "iss": "https://mcp.qencode.com",
  "aud": "https://portal.qencode.com/internal/mcp/derive-session-token",
  "exp": <iat + 60>,
  "iat": <unix-now>,
  "jti": "<uuid-v4>",
  "purpose": "derive_session_token",
  "mcp_user_sub": "user_<uuid>",
  "mcp_instance_id": "<pod-or-process-id>"
}
```

JOSE header: `{"alg": "ES256", "typ": "JWT", "kid": "<current-rs-key-id>"}`.

The `mcp_user_sub` is informational (helps audit logging); the portal still requires `user_sub` in the request body and validates they match.

#### 6.2.2 Portal-side: validation

For each incoming request, the portal MUST:

1. Reject if no `Authorization: Bearer` header.
2. Decode JWT header, look up `kid` in cached JWKS from `https://mcp.qencode.com/.well-known/jwks.json`. Refresh JWKS on cache miss; reject if still unknown.
3. Verify signature with ES256 against the resolved public key.
4. Validate `iss == "https://mcp.qencode.com"`.
5. Validate `aud` exactly matches the request URL. For this endpoint that is `https://portal.qencode.com/internal/mcp/derive-session-token`. NOT wildcard, NOT prefix match. Storage and live (§6.3) validate `aud` against their own URL.
6. **Time validation** with explicit clock-skew tolerance. Define `MAX_SKEW = 30 seconds` (single named constant — used for both bounds; tune in one place).
   - Reject if `now >= exp + MAX_SKEW` (token expired, accounting for receiver clock running fast).
   - Reject if `iat > now + MAX_SKEW` (token issued unreasonably far in the future, accounting for issuer clock running fast).
   - Equivalent positive form: accept iff `(iat - MAX_SKEW) <= now < (exp + MAX_SKEW)`.
   - Rationale: 5s was too tight — NTP-synced servers regularly drift by several seconds during reconvergence and validators across data centers can see one-direction skew. 30s is the standard JWT industry default and matches what Auth0, Okta, and AWS Cognito use.
7. Reject if `(exp - iat) > 120` (cap token lifetime — separate guard, not affected by `MAX_SKEW`; mints SHOULD be 60s).
8. **Replay defense:** check Redis for `jti`. If present → reject (replay), log security event. If absent → SET with TTL = `(exp + MAX_SKEW) - now` (must outlive the validity window so a replay near `exp` is still caught). The Redis used here MUST be the same instance that holds RS state (§9).
9. Validate `purpose` for the endpoint being called. This endpoint requires `derive_session_token`. Storage requires `derive_storage_access`. Live requires `derive_livestream_access`.
10. Validate `body.user_sub == claim.mcp_user_sub` (defense against confused-deputy where a JWT minted for user A is reused with body claiming user B).
11. On any validation failure, return 401 and log: timestamp, source IP, `kid`, `jti` (if parseable), failure reason. Rate-limit by source IP to defend against brute-force enumeration.

#### 6.2.3 Key rotation

- RS rotates its signing key quarterly. New `kid` published in JWKS alongside the previous key for a 30-day grace window; old `kid` then removed.
- Compromise scenario: RS removes the affected `kid` from JWKS immediately; portal's JWKS cache TTL determines propagation time. Recommend portal cache TTL ≤ 5 minutes for this endpoint specifically (longer is fine for OAuth signing keys since access tokens have 1h TTL).

#### 6.2.4 Why JWT over mTLS in v1

- Reuses the JWKS infrastructure already being built for OAuth signing — no second PKI to operate.
- Works through any proxy/load balancer/CDN; doesn't require end-to-end TLS termination control.
- Per-request claims (`mcp_user_sub`, `mcp_instance_id`, `purpose`) are first-class in audit logs.
- Easier dev/test (a dev signing key vs. a dev CA + cert distribution).

This is layered on top of network restrictions (firewall + private VPC), not instead of them. If the threat model changes — MCP server moves to a less-trusted network, compliance demands transport-level identity — mTLS can be added on top without changing the JWT layer.

### 6.3 Storage and live siblings

Media Storage and live streaming use the same RS signing key, 60-second TTL, `jti` replay rule, and body check (`user_sub` matches `mcp_user_sub`) as §6.2. Each call mints a fresh JWT. There is no cache. `aud` is that call's URL and `purpose` is bound to it, so a bearer for one endpoint cannot be replayed against another.

| Endpoint | `purpose` | What the portal does |
| --- | --- | --- |
| `POST /internal/mcp/derive-storage-access` | `derive_storage_access` | Runs one storage op for the account. Body adds `op` (`list_buckets`, `create_bucket`, `list_objects`, `put_object`, `get_object`, `exists`) and that op's fields. Bucket management returns JSON. Object get/put return short-lived presigned URLs. The storage API key stays in the portal. |
| `POST /internal/mcp/derive-livestream-access` | `derive_livestream_access` | Runs one live op. Body adds `op` and that op's fields. The portal exchanges the live project's API key and never returns it. There is no live OAuth scope. `503` with `code: live_project_busy` means another request is still creating the first live project; the RS retries that once. |

Defaults: if `PORTAL_STORAGE_DERIVE_URL` or `PORTAL_LIVESTREAM_DERIVE_URL` is unset, the RS rewrites the path of `PORTAL_DERIVE_URL` (`derive-session-token` → `derive-storage-access` or `derive-livestream-access`). Validation step 5 uses the URL actually called, and step 9 uses that endpoint's `purpose`, not always `derive_session_token`.

---

## 7. Scopes

| Scope | Meaning | v1 |
| ----- | ------- | -- |
| `openid` | Required for OIDC ID token issuance | ✅ |
| `profile` | Adds `name`, `preferred_username` to ID token / userinfo | ✅ |
| `email` | Adds `email`, `email_verified` to ID token / userinfo | ✅ |
| `offline_access` | Issue refresh tokens (omit → access-only) | ✅ |
| `transcoding:read` | Get status of jobs the user has submitted | ✅ |
| `transcoding:write` | Submit and cancel transcoding jobs | ✅ |
| `cdn:read` / `cdn:write` | Not issued | ❌ |
| `streaming:read` / `streaming:write` | Not issued. Live tools use the existing MCP grant; there is no live scope. | ❌ |
| `player:read` / `player:write` | Not issued. `open_player` uses `transcoding:read`. | ❌ |

**Consent screen MUST display human-readable descriptions**, not raw scope strings.

Media Storage and live streaming do not add OAuth scopes. They use the grant the user already approved for this connector, so a new product does not force re-consent. Transcoding tools still check `transcoding:read` or `transcoding:write`.

---

## 8. Security requirements

1. **TLS only**, HSTS preload-eligible, modern cipher suites.
2. **Strict redirect URI matching**: byte-exact, no wildcard hosts.
3. **PKCE S256 mandatory** for all clients (public AND confidential).
4. **`state` parameter required**, validated on callback.
5. **`resource` parameter required** (RFC 8707) — binds tokens to `mcp.qencode.com`.
6. **Refresh token rotation** with reuse detection. Reuse → revoke entire family + alert.
7. **Short access token TTL** (1 h).
8. **CSRF protection** on `/oauth/authorize` consent submission (separate from `state`).
9. **Open-redirect protection**: `redirect_uri` MUST be registered.
10. **Rate limits:** `/token` (per client_id + IP), `/register` (per IP), `/authorize` failures (per user).
11. **Audit log:** every authorize / token / refresh / revoke event with user, client, IP, UA. 90-day retention minimum.
12. **No tokens in URLs** beyond the single-use authorization code.
13. **Key rotation:** signing keys rotate quarterly, JWKS publishes both current and previous for grace period.
14. **No PII in JWT claims** beyond what's needed (`sub`, `project_id`).
15. **Compliance:** confirm SOC 2 scope expansion; ensure GDPR right-to-erasure deletes refresh tokens and connected-app records.
16. **Threat model review** before public launch (account takeover, phishing via fake clients, token theft, replay).

---

## 9. Resource Server (MCP) requirements

For completeness — built by the MCP team, listed here so the contract is clear:

- `GET https://mcp.qencode.com/.well-known/oauth-protected-resource` returns:
  ```json
  {
    "resource": "https://mcp.qencode.com",
    "authorization_servers": ["https://auth.qencode.com"],
    "scopes_supported": ["transcoding:read", "transcoding:write"],
    "bearer_methods_supported": ["header"]
  }
  ```
- All tool calls require `Authorization: Bearer <jwt>`. Missing/invalid → `401 WWW-Authenticate: Bearer realm="mcp.qencode.com", error="invalid_token"`.
- RS verifies JWT locally against JWKS — does NOT call `/introspect` per request.
- RS calls `/internal/mcp/derive-session-token` (§6) to get a Qencode session token, authenticating itself with a signed ES256 JWT (§6.2).
- RS publishes its own JWKS at `https://mcp.qencode.com/.well-known/jwks.json` for the portal to verify §6.2 request JWTs.

### 9.1 RS state: Redis

The RS keeps two kinds of cache, both in Redis (managed instance, e.g. ElastiCache or Memorystore):

| Cache | Key | Value | TTL |
| ----- | --- | ----- | --- |
| Qencode session tokens | `mcp:session:<user_sub>:<project_id>` | session_token + expires_at | until ~1 min before `expires_at` |
| `jti` replay guard for inbound user access tokens (optional but recommended) | `mcp:jti:<jti>` | `1` | matches token `exp` |

Notes:
- **No push invalidation when a user revokes a grant in the portal.** The session token cache simply expires; worst case is a revoked user keeps working for the cache TTL (≤ 1 hour, bounded by the underlying Qencode session token's own lifetime). Acceptable for v1; revisit if compliance requires immediate revocation.
- Redis is also where the portal stores the §6.2 internal-endpoint `jti` replay guard. Whether that's the same Redis instance or a separate one is an implementation choice; same instance simplifies ops.
- All cached values are non-sensitive enough that at-rest encryption beyond Redis's standard managed-service encryption is not required. Session tokens are short-lived and bound to the Qencode account they came from.

---

## 10. Client compatibility checklist

The flow MUST be tested end-to-end against:

- [ ] Claude Desktop (macOS, Windows)
- [ ] Claude Code CLI
- [ ] Cursor
- [ ] Cline (VS Code extension)
- [ ] Continue.dev
- [ ] ChatGPT desktop / OpenAI Apps SDK MCP support
- [ ] A custom MCP client built with the official Python `mcp` SDK
- [ ] A custom MCP client built with the TypeScript `@modelcontextprotocol/sdk`

Any client that conforms to the MCP authorization spec MUST work without code changes.

---

## 11. Test plan

1. **DCR happy path:** unknown client registers → gets `client_id` → completes auth flow → calls MCP tool successfully.
2. **PKCE downgrade attempt:** request with `code_challenge_method=plain` rejected.
3. **Resource binding:** access token issued for `mcp.qencode.com` rejected at a different RS audience.
4. **Refresh rotation reuse:** old refresh token reused after rotation → entire family revoked, security event logged.
5. **Redirect URI tampering:** mismatched URI on `/token` → rejected.
6. **Code reuse:** authorization code redeemed twice → second redemption fails, original session revoked.
7. **Expired token:** RS returns 401 with proper `WWW-Authenticate`.
8. **Revoke:** user clicks Disconnect → subsequent tool calls fail.
9. **Project switching:** user switches active project in consent → token reflects new `project_id`.
10. **Cross-AS attack:** token from a different issuer rejected.

Automated suite + a manual run-through with each client in §10.

---

## 12. Decisions log

### Resolved 2026-05-06

| # | Topic | Decision | See |
| - | ----- | -------- | --- |
| A | Hostname | `auth.qencode.com` is the OAuth `issuer` (final, not changeable post-launch). Sign-in UI reused from portal via shared `.qencode.com` session cookie. | §3.1 |
| B | OIDC layering | OIDC layered on top of OAuth 2.1: ID token, `/userinfo`, `/.well-known/openid-configuration`. | §4.8, §4.9, §5.3 |
| C | Project selection UX | Consent screen shows the user's current/last-used project with a `[change project]` button. First-time grants default to current project; user can pick another before approving. | §4.3 |
| D | Multi-project per user | **One project per grant.** Each OAuth authorization is bound to a single Qencode project. Users with multiple projects re-authorize per project. Multi-project-per-grant is a future change (additive — adds a new scope or token claim). | §4.3, §5.1 |
| E | RS token cache | **Redis** (managed: ElastiCache or Memorystore). Caches per-user Qencode session tokens; same instance also holds the §6.2 `jti` replay guard. | §9.1 |
| F | Internal endpoint auth | **Signed JWT (ES256)** in Bearer header. RS publishes JWKS at `mcp.qencode.com/.well-known/jwks.json`; portal validates and `jti`-dedups. NOT mTLS in v1; can be layered on top later. | §6.2 |
| G | Revocation propagation | **No push invalidation.** RS cache TTL (≤ 1h, bounded by underlying Qencode session token TTL) is acceptable. Revisit if compliance demands immediate revocation. | §9.1 |
| H | TOS / privacy for directory | **Reuse existing Qencode TOS and privacy policy URLs** (`qencode.com/terms`, `qencode.com/privacy`). No MCP-specific documents in v1. | §8 (informational) |
| I | Userinfo audience strategy | **Multi-audience access token.** `aud` claim is an array containing both `https://mcp.qencode.com` and `https://auth.qencode.com/oauth/userinfo`. Single token works at both endpoints. | §4.8, §5.1 |
| J | Subject type | **`public` only** in v1. Same `sub` for a given user across all clients. Pairwise subjects added later only if a customer needs the privacy guarantee. | §5.3 |

### Still open

1. **Anthropic directory submission ownership** — who in Qencode owns the submission process (eng vs. marketing/devrel)? Decision deferred; doesn't block implementation. Submission happens after v1 is deployed and tested.
2. **Session cookie migration** — does the portal currently scope its session cookie to `portal.qencode.com` (host-only) or `.qencode.com` (registrable-domain)? If host-only, plan a one-time re-issue migration; existing users re-login once. Portal team to confirm before §3.1 is implemented.

---

## 13. Out of scope (for follow-ups)

- Device authorization grant (RFC 8628) — useful if MCP runs on headless devices; defer until a customer asks.
- Token exchange (RFC 8693) — useful for delegated multi-service flows; not needed yet.
- Federated login (Google, GitHub) at the portal — orthogonal to MCP.
- Per-tool fine-grained scopes — v1 uses product-level scopes.
- Enterprise org/SSO concepts — handle when Qencode introduces orgs.

---

## Appendix A — Worked example: full auth flow

User adds Qencode connector in Claude Desktop. Claude does:

1. `GET https://mcp.qencode.com/.well-known/oauth-protected-resource` → AS = `https://auth.qencode.com`.
2. `GET https://auth.qencode.com/.well-known/openid-configuration` (or `/oauth-authorization-server`) → endpoints.
3. `POST https://auth.qencode.com/oauth/register` with `{client_name, redirect_uris: ["http://localhost:33418/callback"], ...}` → `client_id = qmcp_pub_abc`.
4. Claude generates `code_verifier` (random 64 bytes), computes `code_challenge = BASE64URL(SHA256(verifier))`. Generates a random `nonce` (since `openid` will be requested).
5. Opens browser to:
   ```
   https://auth.qencode.com/oauth/authorize
     ?response_type=code
     &client_id=qmcp_pub_abc
     &redirect_uri=http://localhost:33418/callback
     &code_challenge=<challenge>
     &code_challenge_method=S256
     &state=<random>
     &nonce=<random>
     &scope=openid+profile+email+offline_access+transcoding:read+transcoding:write
     &resource=https://mcp.qencode.com
   ```
6. AS sees no shared `.qencode.com` session cookie → 302 to `https://portal.qencode.com/login?return_to=<encoded authorize URL>`.
7. User logs into the portal (existing form), portal sets shared `.qencode.com` session cookie, redirects back.
8. AS now sees session → renders consent screen at `auth.qencode.com/oauth/consent`. User picks project, clicks Allow.
9. Browser → `http://localhost:33418/callback?code=<code>&state=<state>`.
10. Claude → `POST https://auth.qencode.com/oauth/token` with `grant_type=authorization_code, code, code_verifier, redirect_uri, client_id, resource=https://mcp.qencode.com`.
11. AS returns `{access_token: <JWT>, id_token: <JWT>, refresh_token, expires_in: 3600, scope: "openid email profile offline_access transcoding:read transcoding:write"}`.
12. Claude verifies the ID token (signature, `iss`, `aud`, `exp`, `nonce`), reads `email`/`name`, displays "Signed in as jane.doe@example.com" in its UI.
13. Claude calls `POST https://mcp.qencode.com/mcp` with `Authorization: Bearer <access_token>` and a `tools/list` JSON-RPC request. (NOT the ID token — that's only for the client to read.)
14. MCP server verifies access token JWT locally, sees `project_id`, calls portal's internal endpoint to derive a Qencode session token, calls Qencode API on user's behalf, returns tool result.
15. 1 hour later: access token expires, Claude does refresh; AS rotates refresh token; new access token + new ID token issued.
16. User clicks Disconnect in Claude → Claude calls `/oauth/revoke` → AS invalidates refresh token → next tool call returns 401.

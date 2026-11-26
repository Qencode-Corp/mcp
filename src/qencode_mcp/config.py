import os
import urllib.parse


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Required environment variable {name} is not set")
    return value


def _load_rs_private_key_pem() -> str:
    path = os.environ.get("MCP_RS_PRIVATE_KEY_PEM_FILE")
    if path:
        with open(path) as f:
            return f.read()
    return _required("MCP_RS_PRIVATE_KEY_PEM")


def _env_bool(name: str, *, default: bool) -> bool:
    """Parse a truthy/falsy env var. Unset/empty → ``default``."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _derive_environment(resource_url: str) -> str:
    """Best-effort qa/prod/dev/stage tag when ``ENVIRONMENT`` is not set explicitly.

    Deliberately a *fallback* only — the authoritative source is the explicit
    ``ENVIRONMENT`` var (see QCD-4520): sniffing a hostname is fragile once
    domains are renamed. Used so a deploy that forgets the var still lands
    rows under a plausible tag rather than blank. The ClickHouse write target
    is separate (DSN path → ``mcp_<env>``); this value is only the row tag.
    """
    host = (urllib.parse.urlparse(resource_url).hostname or "").lower()
    if not host or host in ("localhost", "127.0.0.1"):
        return "dev"
    if "stage" in host:  # mcp-stage, staging, …
        return "stage"
    if "qa" in host or "test" in host:
        return "qa"
    return "prod"


class Config:
    def __init__(self) -> None:
        self.AS_ISSUER = _required("AS_ISSUER")
        self.AS_JWKS_URL = os.environ.get(
            "AS_JWKS_URL", f"{self.AS_ISSUER.rstrip('/')}/.well-known/jwks.json"
        )
        self.RESOURCE_URL = _required("MCP_RESOURCE_URL")
        self.PORTAL_DERIVE_URL = _required("PORTAL_DERIVE_URL")
        # Media Storage bridge endpoint (QCD-4441). Sibling of PORTAL_DERIVE_URL;
        # defaults to it with the path component swapped so existing deployments
        # get it for free. Override explicitly only if the portal moves it.
        self.PORTAL_STORAGE_DERIVE_URL = os.environ.get("PORTAL_STORAGE_DERIVE_URL") or (
            self.PORTAL_DERIVE_URL.replace("derive-session-token", "derive-storage-access")
        )
        # Live streaming bridge (QCD-4904). Same defaulting rule as storage:
        # swap the path on PORTAL_DERIVE_URL so existing deploys need no new env.
        self.PORTAL_LIVESTREAM_DERIVE_URL = os.environ.get("PORTAL_LIVESTREAM_DERIVE_URL") or (
            self.PORTAL_DERIVE_URL.replace(
                "derive-session-token", "derive-livestream-access"
            )
        )
        # HTTP timeout for portal derive POSTs (session + storage). Must outlast
        # the portal handler's worst case (~10 s /v1/access_token exchange +
        # ~10 s player DB lookup). A 10 s client timeout aborted before the
        # portal answered, so we never saw the error it was about to return.
        # Default 30 s; non-positive values fall back to the default.
        _portal_timeout = _env_float("PORTAL_DERIVE_TIMEOUT", 30.0)
        self.PORTAL_DERIVE_TIMEOUT = _portal_timeout if _portal_timeout > 0 else 30.0
        self.QENCODE_API_BASE = os.environ.get("QENCODE_API_BASE", "https://api.qencode.com")
        self.RS_PRIVATE_KEY_PEM = _load_rs_private_key_pem()
        self.MCP_INSTANCE_ID = os.environ.get("MCP_INSTANCE_ID", "mcp-default")
        self.HTTP_HOST = os.environ.get("HTTP_HOST", "0.0.0.0")
        self.HTTP_PORT = int(os.environ.get("HTTP_PORT", "8080"))
        # Optional: OpenAI Apps domain-verification token. When set, served as
        # plain text at /.well-known/openai-apps-challenge so OpenAI can verify
        # domain ownership during app submission. Unset → endpoint returns 404.
        self.OPENAI_APPS_CHALLENGE_TOKEN = os.environ.get("OPENAI_APPS_CHALLENGE_TOKEN")
        # Glama connector ownership claim → /.well-known/glama.json.
        # Set GLAMA_MAINTAINER_EMAIL (or GLAMA_MAINTAINER_EMAILS, comma-
        # separated) to serve the claim. Unset → the endpoint returns 404.
        _glama_emails_raw = (
            os.environ.get("GLAMA_MAINTAINER_EMAIL")
            or os.environ.get("GLAMA_MAINTAINER_EMAILS")
            or ""
        )
        self.GLAMA_MAINTAINER_EMAILS: list[str] = [
            e.strip() for e in _glama_emails_raw.split(",") if e.strip()
        ]
        # Fallback Qencode Player license key for the inline widget, used when
        # the portal derive response carries no per-user `player_license_key`.
        # PUBLIC client-side site-key, not a credential, but kept out of source
        # (QCD-5452): set QENCODE_PLAYER_LICENSE_KEY per deployment. Unset → no
        # fallback; users without a portal-minted key get no inline player.
        self.QENCODE_PLAYER_LICENSE_KEY = os.environ.get("QENCODE_PLAYER_LICENSE_KEY", "")
        # Player environment passed to qPlayer ("qa" | "prod"). Defaults to prod.
        self.QENCODE_PLAYER_ENV = os.environ.get("QENCODE_PLAYER_ENV", "prod")
        # QA-only OpenAI review diagnostic. When enabled, the server omits the
        # inline player tool and its ui:// resources from discovery. It exists
        # solely to isolate a failing third-party review scan; never enable it
        # in a normal deployment.
        self.MCP_REVIEW_HIDE_PLAYER = _env_bool("MCP_REVIEW_HIDE_PLAYER", default=False)
        # Second QA-only review diagnostic: retain `open_player` in tools/list
        # but remove its UI metadata and every player `ui://` resource. This
        # distinguishes tool discovery from the widget/CSP review path. If both
        # diagnostic flags are set, MCP_REVIEW_HIDE_PLAYER takes precedence.
        self.MCP_REVIEW_PLAYER_TOOL_ONLY = _env_bool(
            "MCP_REVIEW_PLAYER_TOOL_ONLY", default=False
        )
        # Third QA-only review diagnostic: expose the same tool through a
        # static UI resource with no resource metadata, external scripts, or
        # nested frame. This isolates generic UI-template review from the
        # production player HTML/CSP. Hide-player and tool-only take precedence.
        self.MCP_REVIEW_PLAYER_MINIMAL_UI = _env_bool(
            "MCP_REVIEW_PLAYER_MINIMAL_UI", default=False
        )
        # Fourth QA-only review diagnostic: keep the same static placeholder
        # but attach the production player widget metadata. This isolates CSP
        # and frame-policy review from player HTML/JavaScript. The preceding
        # three diagnostic flags take precedence.
        self.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP = _env_bool(
            "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP", default=False
        )
        # Fifth QA-only review diagnostic: retain production CSP origin lists
        # but remove iframe and redirect declarations. This isolates the
        # stricter nested-frame review path. The preceding flags take priority.
        self.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME = _env_bool(
            "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME", default=False
        )
        # Sixth QA-only review diagnostic: retain only the OpenAI redirect
        # allowlist from the nested-player path, not either iframe declaration.
        # Hide-player and tool-only take priority; this profile takes priority
        # over the other minimal-UI CSP variants.
        self.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY = _env_bool(
            "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY", default=False
        )
        # Seventh QA-only review diagnostic: restore the OpenAI iframe
        # declaration alongside its redirect allowlist, while retaining the
        # absence of the standard ``ui.csp.frameDomains`` declaration.
        # Hide-player and tool-only take priority; this profile takes priority
        # over the other minimal-UI CSP variants.
        self.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY = _env_bool(
            "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY", default=False
        )

        # Eighth QA-only review diagnostic: restore only the standard
        # ``ui.csp.frameDomains`` declaration. The OpenAI-specific frame and
        # redirect fields stay absent so this confirms whether the standard
        # iframe declaration alone triggers the review scan.
        # Hide-player and tool-only take priority; this profile takes priority
        # over the other minimal-UI CSP variants.
        self.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY = _env_bool(
            "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY", default=False
        )

        # ---------------------------------------------------------------
        # Usage analytics (QCD-4520). ALL vars here are OPTIONAL and default
        # to OFF: this module must never make the process exit on startup
        # (unlike the _required(...) vars above) so local/offline/NO_NETWORK
        # runs and existing deploys are unaffected. When CLICKHOUSE_DSN is
        # unset, tracking is a no-op end to end.
        # ---------------------------------------------------------------
        # ClickHouse HTTP endpoint, e.g.
        # "https://user:pass@clickhouse.example.com:8443/mcp_qa".
        # The path selects the per-environment database. We POST inserts
        # over HTTP via httpx.
        self.CLICKHOUSE_DSN = os.environ.get("CLICKHOUSE_DSN")
        # Auto-on when a DSN is present; an explicit USAGE_TRACKING_ENABLED
        # still wins (e.g. to force-off in an env that happens to have a DSN).
        self.USAGE_TRACKING_ENABLED = _env_bool(
            "USAGE_TRACKING_ENABLED", default=bool(self.CLICKHOUSE_DSN)
        )
        # qa / prod / dev / stage tag stamped on every row. Explicit var is
        # authoritative; fall back to a hostname heuristic only if unset.
        self.ENVIRONMENT = os.environ.get("ENVIRONMENT") or _derive_environment(self.RESOURCE_URL)
        # Salt for the one-way hash of the token `sub` (sensitive; see QCD-4481).
        # Without it we store no user-level identifier (hashing is skipped).
        self.USER_SUB_HASH_SALT = os.environ.get("USER_SUB_HASH_SALT")
        # Target table within the DSN database. Prefer the unqualified name —
        # the DB comes from the DSN path. Fully-qualified ``db.table`` still
        # works if an operator overrides it.
        self.CLICKHOUSE_TABLE = os.environ.get("CLICKHOUSE_TABLE", "tool_usage")
        # Background-writer batching + backpressure knobs.
        self.USAGE_BATCH_SIZE = _env_int("USAGE_BATCH_SIZE", 100)
        self.USAGE_FLUSH_INTERVAL = _env_float("USAGE_FLUSH_INTERVAL", 5.0)
        self.USAGE_QUEUE_MAX = _env_int("USAGE_QUEUE_MAX", 10_000)
        self.CLICKHOUSE_TIMEOUT = _env_float("CLICKHOUSE_TIMEOUT", 5.0)
        # Send the `async_insert` / `wait_for_async_insert` settings on inserts.
        # Supported on ClickHouse 26.x. Set false only if
        # pointing at a pre-21.11 server, where these settings are unknown.
        self.CLICKHOUSE_ASYNC_INSERT = _env_bool("CLICKHOUSE_ASYNC_INSERT", default=True)
        # TLS verification for an https:// DSN. Default on (verify the chain).
        # Set false only for a self-signed cert on a trusted internal host, or
        # point CLICKHOUSE_CA_CERT at a CA bundle to verify against a private CA.
        # Ignored for an http:// DSN. CA-cert path (when set) wins over the bool.
        self.CLICKHOUSE_TLS_VERIFY = _env_bool("CLICKHOUSE_TLS_VERIFY", default=True)
        self.CLICKHOUSE_CA_CERT = os.environ.get("CLICKHOUSE_CA_CERT") or None

    @property
    def usage_tracking_active(self) -> bool:
        """True only when tracking is enabled AND a sink target is configured.

        The single switch the instrumentation and emitter consult. Keeping the
        DSN check here means every downstream component degrades to a no-op
        together — no partial state where the queue fills but nothing drains.
        """
        return bool(self.USAGE_TRACKING_ENABLED and self.CLICKHOUSE_DSN)


config = Config()

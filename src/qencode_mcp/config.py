import os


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
        self.QENCODE_API_BASE = os.environ.get("QENCODE_API_BASE", "https://api.qencode.com")
        self.RS_PRIVATE_KEY_PEM = _load_rs_private_key_pem()
        self.MCP_INSTANCE_ID = os.environ.get("MCP_INSTANCE_ID", "mcp-default")
        self.HTTP_HOST = os.environ.get("HTTP_HOST", "0.0.0.0")
        self.HTTP_PORT = int(os.environ.get("HTTP_PORT", "8080"))
        # Optional: OpenAI Apps domain-verification token. When set, served as
        # plain text at /.well-known/openai-apps-challenge so OpenAI can verify
        # domain ownership during app submission. Unset → endpoint returns 404.
        self.OPENAI_APPS_CHALLENGE_TOKEN = os.environ.get("OPENAI_APPS_CHALLENGE_TOKEN")


config = Config()

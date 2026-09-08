# Glama directory introspection image — NOT the production Resource Server.
#
# Production is OAuth streamable HTTP at https://mcp.qencode.com/mcp.
# This image speaks MCP over stdin/stdout so Glama can call initialize /
# tools/list / prompts/list and assign a quality score. tools/call is refused.
#
# Glama admin: point the Dockerfile at this file, CMD/entrypoint qencode-mcp-inspect.
# Do not set production secrets as build args or ENV.

FROM python:3.12-slim-bookworm

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN pip install --no-cache-dir . \
    && useradd --system --uid 10001 --home /app --shell /usr/sbin/nologin app \
    && chown -R app:app /app

USER 10001

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    QENCODE_MCP_INSPECT=1

# stdio — no port. Glama (or mcp-proxy) talks to stdin/stdout.
ENTRYPOINT ["qencode-mcp-inspect"]

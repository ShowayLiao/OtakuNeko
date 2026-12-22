FROM ghcr.io/astral-sh/uv:0.10.10 AS uv

FROM python:3.12-slim-bookworm AS builder

COPY --from=uv /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app/business
COPY business/pyproject.toml business/uv.lock ./
COPY src /app/src
COPY migrations /app/migrations

# Locked runtime install for both the main backend and the first-party MCP
# sidecars: PostgreSQL pool driver, MCP SDK/transport and argon2id hashing.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --refresh-package otakuneko-backend --extra postgresql --extra mcp

FROM python:3.12-slim-bookworm AS runtime

ENV PATH="/app/business/.venv/bin:${PATH}" \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app/business
RUN useradd --system --uid 10001 --create-home appuser \
    && mkdir -p /data/attachments \
    && chown -R appuser:appuser /data

COPY --from=builder --chown=appuser:appuser /app/business/.venv ./.venv
COPY --from=builder /app/src/harness_core /app/src/harness_core
COPY --from=builder /app/src/harness_adapters /app/src/harness_adapters
COPY --from=builder /app/src/harness_application /app/src/harness_application
COPY --from=builder /app/src/harness_host /app/src/harness_host

USER appuser
EXPOSE 8000
# The same image runs the main backend (default) and MCP sidecars via
# `command: ["otakuneko-mcp"]` in compose.cloud.yml.
CMD ["otakuneko-backend"]

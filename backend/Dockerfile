# Multi-stage production Dockerfile for Tidal RCA FastAPI backend + stdio/http FastMCP

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Install locked dependencies first for Docker layer caching
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Copy application code, sandbox scripts/logs, and optional eval artifact
COPY backend ./backend
COPY sandbox ./sandbox
COPY evals ./evals

FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    MCP_TRANSPORT=stdio \
    MCP_SERVER_SCRIPT=/app/sandbox/mcp_server.py \
    SANDBOX_LOGS_DIR=/app/sandbox/sandbox_logs

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/backend /app/backend
COPY --from=builder /app/sandbox /app/sandbox
COPY --from=builder /app/evals /app/evals

RUN useradd --create-home --shell /usr/sbin/nologin appuser && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "uvicorn backend.app.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

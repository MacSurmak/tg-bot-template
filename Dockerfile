# syntax=docker/dockerfile:1.7

FROM python:3.11-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1     UV_LINK_MODE=copy

COPY pyproject.toml ./
COPY src ./src
RUN uv venv /app/.venv &&     uv pip install --python /app/.venv/bin/python --no-cache .

FROM python:3.11-slim AS runtime
WORKDIR /app

RUN groupadd --system --gid 10001 botgroup &&     useradd --system --uid 10001 --gid botgroup --create-home botuser

COPY --from=builder /app/.venv /app/.venv
COPY --chown=botuser:botgroup src ./src
COPY --chown=botuser:botgroup locales ./locales
COPY --chown=botuser:botgroup migrations ./migrations
COPY --chown=botuser:botgroup alembic.ini ./alembic.ini

ENV PATH="/app/.venv/bin:${PATH}"     PYTHONDONTWRITEBYTECODE=1     PYTHONUNBUFFERED=1

USER botuser
STOPSIGNAL SIGTERM

CMD ["sh", "-c", "alembic upgrade head && exec python -m bot_core.main"]

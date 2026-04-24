# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# Install uv
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

WORKDIR /app

# Install deps first (cache-friendly)
COPY pyproject.toml ./
RUN uv sync --no-dev --no-install-project

# Copy source and install project
COPY src ./src
COPY README.md ./
RUN uv sync --no-dev

EXPOSE 8000

# Non-root user
RUN useradd --create-home --shell /bin/bash app && chown -R app:app /app
USER app

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8000/health').raise_for_status()" || exit 1

CMD ["uv", "run", "uvicorn", "fhir_mapping_agent.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

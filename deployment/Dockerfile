# PracticeVision AI Backend Production Container
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# System libraries required by OpenCV headless and psycopg
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libgl1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Non-root runtime user
RUN groupadd --gid 10001 practicevision \
    && useradd --uid 10001 --gid practicevision --shell /bin/bash --create-home practicevision

COPY pyproject.toml alembic.ini ./
COPY practicevision ./practicevision

# Install backend + database + AI runtime dependencies (no secrets baked into image)
RUN pip install --upgrade pip \
    && pip install ".[backend]"

RUN chown -R practicevision:practicevision /app
USER practicevision

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/v1/ready || exit 1

CMD ["sh", "-c", "alembic upgrade head && uvicorn practicevision.backend.main:app --host 0.0.0.0 --port 8000"]

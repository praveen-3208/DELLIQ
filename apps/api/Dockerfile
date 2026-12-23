# DELLIQ Backend API (FastAPI + SQLAlchemy + Alembic)
# Build context MUST be the repository root so /workspace/apps/api preserves
# path depth expected by app/config.py and app/routers/ops.py.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /workspace/apps/api

# Install runtime dependencies only (binary wheels; no compiler toolchain needed)
COPY apps/api/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy only required runtime application and Alembic migration files
COPY apps/api/alembic.ini ./alembic.ini
COPY apps/api/alembic ./alembic
COPY apps/api/app ./app

# Create non-root runtime user (UID/GID 10001)
RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin appuser \
    && chown -R 10001:10001 /workspace

USER 10001:10001

EXPOSE 8000

# Database-aware readiness check: fails if /healthz reports degraded DB status
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import json, sys, urllib.request; d=json.loads(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).read()); sys.exit(0 if d.get('status')=='ok' and d.get('database', {}).get('connected') is True else 1)"

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-server-header"]

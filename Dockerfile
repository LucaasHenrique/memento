FROM ghcr.io/astral-sh/uv:0.12.10@sha256:2bb3ebca0a796a155094a27773d290c4b074572e6107f171d88d086682fd2500 AS uv
FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS base

FROM base AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
ARG MEMENTO_SEMANTIC=0
RUN if [ "$MEMENTO_SEMANTIC" = 1 ]; then set -- --extra semantic; else set --; fi \
    && uv sync --locked --no-dev --no-editable --extra postgres "$@"

FROM base
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --no-create-home app \
    && install -d -m 0700 -o app -g app /data
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY scripts/backup.py ./scripts/backup.py
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=5 \
    CMD ["python", "-c", "import os, socket; from memento.config import memento_environment; env = memento_environment(os.environ); host = env.get('MEMENTO_HOST', '127.0.0.1'); port = int(env.get('MEMENTO_PORT', '8000')); socket.create_connection(('127.0.0.1' if host == '0.0.0.0' else host, port), timeout=2).close()"]
CMD ["python", "-m", "memento"]

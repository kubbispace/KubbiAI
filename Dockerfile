# KubbiAI SPA: Vite builds into ../src/kubbiai/static/app (served at /kubbi/app).
FROM node:26.14.0-trixie-slim AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web ./
RUN npm run build

FROM python:3.14-slim
# Command-line tools for the isolated sandbox shell and lightweight meeting keyframe extraction.
RUN apt-get update && apt-get install -y --no-install-recommends jq ripgrep curl unzip ffmpeg \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
RUN pip install --no-cache-dir uv==0.13.13
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --extra sandbox
COPY README.md ./
COPY src ./src
COPY --from=web /build/src/kubbiai/static/app ./src/kubbiai/static/app
RUN uv sync --locked --no-dev --extra sandbox && useradd --uid 10001 --create-home kubbiai \
    && mkdir -p /app/.local && chown -R 10001:10001 /app/.local
ENV PATH="/app/.venv/bin:$PATH"
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["kubbiai"]
CMD ["gateway", "--host", "0.0.0.0", "--port", "8081"]

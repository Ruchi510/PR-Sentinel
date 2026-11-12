FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim@sha256:e5b65587bce7de595f299855d7385fe7fca39b8a74baa261ba1b7147afa78e58 AS build

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev


FROM python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2

RUN useradd --create-home --uid 10001 sentinel
WORKDIR /app

COPY --from=build --chown=sentinel:sentinel /app /app

# The venv is on PATH, so the agent starts the MCP server directly. The default
# setting spawns it through uv, which is a build-time tool and is not in this image.
# Tags move. A rebuild a year from now should produce the same image, so both bases
# are pinned by digest as well as tag.
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    MCP_SERVER_COMMAND="pr-sentinel-mcp" \
    SQLITE_PATH="/data/pr_sentinel.sqlite3"

RUN mkdir -p /data && chown sentinel:sentinel /data
USER sentinel
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"

CMD ["uvicorn", "webhook.app:app", "--host", "0.0.0.0", "--port", "8000"]

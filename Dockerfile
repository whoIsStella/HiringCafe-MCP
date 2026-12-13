# For local HTTP clients. Publish the port on loopback only.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable
COPY tests ./tests
RUN .venv/bin/python -m unittest discover -s tests

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    HOME=/home/mcp \
    MCP_TRANSPORT=streamable-http \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8000
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin mcp
COPY --from=build /app/.venv ./.venv
USER mcp
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:' + (os.getenv('PORT') or os.environ['MCP_PORT']) + '/health',timeout=3).close()"
CMD ["hiringcafe-mcp"]

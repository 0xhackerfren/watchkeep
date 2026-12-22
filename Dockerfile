# syntax=docker/dockerfile:1
# WATCHKEEP demo image. Stdio MCP: no port is exposed; the MCP client
# spawns the process and speaks to it over stdin/stdout.
# Default command runs the fixture snapshot, which needs no secrets
# and no network.
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --system watchkeep \
    && useradd --system --gid watchkeep --home-dir /opt/watchkeep watchkeep \
    && mkdir -p /opt/watchkeep /var/lib/watchkeep \
    && chown -R watchkeep:watchkeep /opt/watchkeep /var/lib/watchkeep

WORKDIR /opt/watchkeep

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir ".[mcp]" \
    && chown -R watchkeep:watchkeep /opt/watchkeep

USER watchkeep

HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD python -c "import watchkeep" || exit 1

CMD ["watchkeep", "snapshot"]

FROM python:3.12-slim-trixie
LABEL org.opencontainers.image.source=https://github.com/microbiomedata/nmdc-server

RUN apt clean
RUN apt-get upgrade
RUN apt-get update

# Keep the postgres-client-* version below in sync with:
#   - .github/workflows/server.yml
#   - docker-compose.yml
#
# Note: We updated the base OS of this image from "bookworm" (Debian 12) to "trixie" (Debian 13)
#       in December, 2026. In "trixie", `apt-get install` doesn't find `postgresql-client-15` by
#       default; so we install `postgresql-common` and run one of the scripts it comes with, in
#       order to enable `apt-get install` to find `postgresql-client-15`.
#
RUN apt-get install -y ca-certificates curl postgresql-common \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install -y postgresql-client-15 git libpq-dev libc6-dev gcc \
    && rm -rf /var/lib/apt/lists/*

# Install uv
COPY --from=ghcr.io/astral-sh/uv:0.11.15 /uv /uvx /bin/

# Configure global uv options
ENV UV_PYTHON_DOWNLOADS=0
ENV UV_COMPILE_BYTECODE=1
ENV UV_NO_DEV=1

# Install the project's dependencies from the lockfile and cache
# the environment in a dedicated layer.
WORKDIR /app
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project

# Install the project itself.
COPY . /app/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked

# Activate the virtual environment
ENV PATH="/app/.venv/bin:$PATH"

COPY .env.production /app/.env
RUN chmod +x /app/start.sh
WORKDIR /app/
CMD ["/app/start.sh"]
